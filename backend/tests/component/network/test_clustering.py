"""Network clustering transform (modularity / k-means) — model reduction.

Reduces a workbook model to fewer buses and checks the reduced model is smaller,
carries a busmap, and rebuilds into a valid network. k-means must degrade
cleanly (scikit-learn is optional and not installed here).
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import HTTPException

from backend.component.network.reduction.cluster_model import cluster_model
from backend.run.engine.network import build_network
from backend.run.engine.network.serialize import network_to_model

SCENARIO = {"discountRate": 0.0}


def _path_model(n_buses: int = 4) -> dict[str, list[dict[str, Any]]]:
    """A linear chain of buses (A-B-C-…) with a generator at one end and a load
    at the other; each bus on a distinct x coordinate."""
    buses = [chr(ord("A") + i) for i in range(n_buses)]
    snaps = ["2030-01-01T00:00:00", "2030-01-01T01:00:00"]
    return {
        "buses": [
            {"name": b, "v_nom": 380.0, "x": float(i), "y": 0.0}
            for i, b in enumerate(buses)
        ],
        "carriers": [{"name": "gas"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "lines": [
            {
                "name": f"{buses[i]}{buses[i + 1]}",
                "bus0": buses[i],
                "bus1": buses[i + 1],
                "x": 0.1,
                "r": 0.01,
                "s_nom": 500.0,
            }
            for i in range(n_buses - 1)
        ],
        "generators": [
            {
                "name": "G",
                "bus": buses[0],
                "carrier": "gas",
                "p_nom": 900.0,
                "marginal_cost": 10.0,
            }
        ],
        "loads": [{"name": "L", "bus": buses[-1], "p_set": 300.0}],
        "loads-p_set": [{"snapshot": s, "L": 300.0} for s in snaps],
    }


def test_modularity_clustering_reduces_buses() -> None:
    res = cluster_model(
        _path_model(4), n_clusters=2, method="modularity", scenario=SCENARIO
    )
    assert res["before"]["buses"] == 4
    assert res["after"]["buses"] == 2
    assert len(res["model"]["buses"]) == 2
    # busmap covers every original bus and lands on exactly 2 clusters
    assert len(res["busmap"]) == 4
    assert len(set(res["busmap"].values())) == 2
    # generation + load survive the aggregation
    assert res["model"].get("generators")
    assert res["model"].get("loads")
    # the reduced model rebuilds into a valid 2-bus network
    net, _ = build_network(res["model"], SCENARIO, {})
    assert len(net.buses) == 2


def _islands_model() -> dict[str, list[dict[str, Any]]]:
    """Two disconnected islands (A-B and C-D, no line between) — the shape where
    a single-node reduction must still reach one bus."""
    m = _path_model(4)
    # Drop the B-C line so {A,B} and {C,D} are separate connected components.
    m["lines"] = [ln for ln in m["lines"] if ln["name"] != "BC"]
    return m


def test_single_node_collapses_everything_onto_one_bus() -> None:
    res = cluster_model(_islands_model(), n_clusters=1, method="single", scenario=SCENARIO)
    assert res["method"] == "single"
    assert res["before"]["buses"] == 4
    assert res["after"]["buses"] == 1
    assert res["after"]["lines"] == 0  # every line becomes intra-cluster and drops
    # every original bus maps to the one surviving bus
    assert len(set(res["busmap"].values())) == 1
    net, _ = build_network(res["model"], SCENARIO, {})
    assert len(net.buses) == 1


def test_single_node_ignores_cluster_count_bounds() -> None:
    # n_clusters is irrelevant for "single" — an out-of-range value must not raise.
    res = cluster_model(_path_model(4), n_clusters=999, method="single", scenario=SCENARIO)
    assert res["after"]["buses"] == 1


def _two_load_model() -> dict[str, list[dict[str, Any]]]:
    """Path model with a second load, so merging loads is observable (2 → 1)."""
    m = _path_model(4)
    snaps = [r["snapshot"] for r in m["snapshots"]]
    m["loads"] = [
        {"name": "L1", "bus": "B", "p_set": 300.0},
        {"name": "L2", "bus": "D", "p_set": 200.0},
    ]
    m["loads-p_set"] = [{"snapshot": s, "L1": 300.0, "L2": 200.0} for s in snaps]
    return m


def test_single_node_merges_loads_into_one() -> None:
    # The "merge loads into a single load" option: aggregating the Load one-port
    # on the single bus collapses both loads to one row (demand summed: 500 MW).
    res = cluster_model(
        _two_load_model(),
        n_clusters=1,
        method="single",
        aggregate_components=["Load"],
        scenario=SCENARIO,
    )
    assert res["after"]["buses"] == 1
    assert res["after"]["loads"] == 1
    net, _ = build_network(res["model"], SCENARIO, {})
    assert len(net.loads) == 1
    # Total demand is preserved through the merge (300 + 200 = 500 MW).
    total = float(net.loads_t.p_set.sum(axis=1).iloc[0]) or float(net.loads.p_set.iloc[0])
    assert total == pytest.approx(500.0)


def test_single_node_without_aggregation_keeps_loads_split() -> None:
    # Default (no aggregate_components): loads are only reassigned to the one bus.
    res = cluster_model(_two_load_model(), n_clusters=1, method="single", scenario=SCENARIO)
    assert res["after"]["buses"] == 1
    assert res["after"]["loads"] == 2


def test_serialized_model_is_json_safe_with_subnetworks() -> None:
    """Regression: sub_networks carry a live SubNetwork object; the serialized
    model must drop it (and any non-scalar) so the HTTP response serialises."""
    net, _ = build_network(_path_model(4), SCENARIO, {})
    net.determine_network_topology()  # populates sub_networks (with an `obj` col)
    assert len(net.sub_networks) > 0
    model = network_to_model(net)
    assert "sub_networks" not in model
    json.dumps(model)  # must not raise (this is what FastAPI does for the response)


def test_clustered_result_is_json_serializable() -> None:
    net, _ = build_network(_path_model(4), SCENARIO, {})
    net.determine_network_topology()
    res = cluster_model(
        _path_model(4), n_clusters=2, method="modularity", scenario=SCENARIO
    )
    json.dumps(res)  # the whole transform response must serialise


def test_clustering_rejects_bad_target() -> None:
    with pytest.raises(HTTPException):
        cluster_model(_path_model(4), n_clusters=4, scenario=SCENARIO)  # == bus count
    with pytest.raises(HTTPException):
        cluster_model(_path_model(4), n_clusters=0, scenario=SCENARIO)


def test_kmeans_clustering_reduces_buses() -> None:
    # scikit-learn is a dependency, so spatial k-means runs (buses have distinct x).
    res = cluster_model(
        _path_model(4), n_clusters=2, method="kmeans", scenario=SCENARIO
    )
    assert res["method"] == "kmeans"
    assert res["before"]["buses"] == 4
    assert res["after"]["buses"] == 2
    assert len(set(res["busmap"].values())) == 2


def _mixed_attr_model() -> dict[str, list[dict[str, Any]]]:
    """Path model where buses disagree on carrier + unit so a k-means cluster
    ({A,B} and {C,D} by x) mixes them: A/C=AC, B/D=DC; units kV vs a 'kv' typo."""
    m = _path_model(4)
    m["carriers"] = [{"name": "gas"}, {"name": "AC"}, {"name": "DC"}]
    carrier = {"A": "AC", "B": "DC", "C": "AC", "D": "DC"}
    unit = {"A": "kV", "B": "kv", "C": "kV", "D": "kV"}
    for row in m["buses"]:
        row["carrier"] = carrier[row["name"]]
        row["unit"] = unit[row["name"]]
    return m


def test_clustering_resolves_attribute_conflicts_by_default() -> None:
    # Default resolve_conflicts=True → merge AC+DC (and kV/kv) by most-common value.
    res = cluster_model(
        _mixed_attr_model(), n_clusters=2, method="kmeans", scenario=SCENARIO
    )
    assert res["after"]["buses"] == 2
    assert set(res["resolvedConflicts"]) >= {"carrier", "unit"}
    # the merged model still rebuilds into a valid network
    net, _ = build_network(res["model"], SCENARIO, {})
    assert len(net.buses) == 2


def test_clustering_strict_mode_reports_conflicting_attributes() -> None:
    with pytest.raises(HTTPException) as ei:
        cluster_model(
            _mixed_attr_model(),
            n_clusters=2,
            method="kmeans",
            resolve_conflicts=False,
            scenario=SCENARIO,
        )
    detail = str(ei.value.detail).lower()
    assert "carrier" in detail or "unit" in detail
    assert "merge conflicting attributes" in detail


def _vmag_model() -> dict[str, list[dict[str, Any]]]:
    """Two buses with differing v_mag_pu_set (a numeric attr PyPSA has no default
    aggregation for) that cluster into one."""
    snaps = ["2030-01-01T00:00:00", "2030-01-01T01:00:00"]
    return {
        "buses": [
            {"name": "A", "v_nom": 380.0, "x": 0.0, "y": 0.0, "v_mag_pu_set": 1.0},
            {"name": "B", "v_nom": 380.0, "x": 1.0, "y": 0.0, "v_mag_pu_set": 1.2},
        ],
        "carriers": [{"name": "gas"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "lines": [
            {
                "name": "AB",
                "bus0": "A",
                "bus1": "B",
                "x": 0.1,
                "r": 0.01,
                "s_nom": 500.0,
            }
        ],
        "generators": [
            {
                "name": "G",
                "bus": "A",
                "carrier": "gas",
                "p_nom": 900.0,
                "marginal_cost": 10.0,
            }
        ],
        "loads": [{"name": "L", "bus": "B", "p_set": 300.0}],
        "loads-p_set": [{"snapshot": s, "L": 300.0} for s in snaps],
    }


@pytest.mark.parametrize(
    "strategy,expected",
    [("mean", 1.1), ("max", 1.2), ("min", 1.0), ("zero", 0.0), ("default", 1.0)],
)
def test_clustering_numeric_conflict_strategy(strategy: str, expected: float) -> None:
    res = cluster_model(
        _vmag_model(),
        n_clusters=1,
        method="modularity",
        conflict_strategy=strategy,
        scenario=SCENARIO,
    )
    assert "v_mag_pu_set" in res["resolvedConflicts"]
    net, _ = build_network(res["model"], SCENARIO, {})
    assert float(net.buses["v_mag_pu_set"].iloc[0]) == pytest.approx(expected)


def test_kmeans_requires_distinct_coordinates() -> None:
    # All buses on the same coordinate → k-means has no spatial signal → 400.
    model = _path_model(4)
    for row in model["buses"]:
        row["x"] = 0.0
        row["y"] = 0.0
    with pytest.raises(HTTPException):
        cluster_model(model, n_clusters=2, method="kmeans", scenario=SCENARIO)


# ── Aggregate buses by a workbook column (e.g. province) ────────────────────
def _region_model() -> dict[str, list[dict[str, Any]]]:
    """Path model whose 4 buses carry a ``region`` column: A/B=north, C/D=south."""
    m = _path_model(4)
    region = {"A": "north", "B": "north", "C": "south", "D": "south"}
    for row in m["buses"]:
        row["region"] = region[row["name"]]
    return m


def test_group_by_column_merges_buses_sharing_a_value() -> None:
    res = cluster_model(
        _region_model(), n_clusters=99, group_by_column="region", scenario=SCENARIO
    )
    assert res["method"] == "column:region"
    assert res["groupByColumn"] == "region"
    assert res["before"]["buses"] == 4
    assert res["after"]["buses"] == 2
    # busmap groups exactly by the region value
    assert res["busmap"] == {"A": "north", "B": "north", "C": "south", "D": "south"}
    net, _ = build_network(res["model"], SCENARIO, {})
    assert len(net.buses) == 2


def test_group_by_column_keeps_blank_valued_buses_separate() -> None:
    m = _region_model()
    # Blank out one bus's region → it must stay on its own, not merge with the other blank.
    m["buses"][2]["region"] = ""  # C
    res = cluster_model(m, n_clusters=99, group_by_column="region", scenario=SCENARIO)
    # north {A,B} merges; C (blank) alone; D (south) alone → 3 buses
    assert res["after"]["buses"] == 3
    assert res["busmap"]["C"] == "C"


def test_group_by_missing_column_raises() -> None:
    with pytest.raises(HTTPException):
        cluster_model(
            _path_model(4), n_clusters=99, group_by_column="nope", scenario=SCENARIO
        )


def test_group_by_column_merging_nothing_raises() -> None:
    # Every bus a distinct region → nothing to merge.
    m = _path_model(4)
    for i, row in enumerate(m["buses"]):
        row["region"] = f"r{i}"
    with pytest.raises(HTTPException):
        cluster_model(m, n_clusters=99, group_by_column="region", scenario=SCENARIO)


# ── Aggregate one-port components by carrier per merged bus ─────────────────
def _two_gas_model() -> dict[str, list[dict[str, Any]]]:
    """4-bus path with two gas generators (on A and B, which cluster together)
    plus two batteries, so carrier-aggregation is observable."""
    m = _region_model()
    m["carriers"] = [{"name": "gas"}, {"name": "battery"}]
    m["generators"] = [
        {
            "name": "g1",
            "bus": "A",
            "carrier": "gas",
            "p_nom": 100.0,
            "marginal_cost": 10.0,
        },
        {
            "name": "g2",
            "bus": "B",
            "carrier": "gas",
            "p_nom": 200.0,
            "marginal_cost": 12.0,
        },
    ]
    m["storage_units"] = [
        {"name": "s1", "bus": "A", "carrier": "battery", "p_nom": 10.0},
        {"name": "s2", "bus": "B", "carrier": "battery", "p_nom": 20.0},
    ]
    return m


def test_component_aggregation_collapses_generators_by_carrier() -> None:
    res = cluster_model(
        _two_gas_model(),
        n_clusters=99,
        group_by_column="region",
        aggregate_components=["Generator", "StorageUnit"],
        scenario=SCENARIO,
    )
    assert res["aggregatedComponents"] == ["Generator", "StorageUnit"]
    # A+B both 'north': two gas gens → one; two batteries → one
    assert res["after"]["generators"] == 1
    assert res["after"]["storageUnits"] == 1
    gens = res["model"]["generators"]
    assert float(gens[0]["p_nom"]) == pytest.approx(300.0)  # p_nom summed
    net, _ = build_network(res["model"], SCENARIO, {})
    assert len(net.generators) == 1


def test_component_aggregation_off_by_default_leaves_components_split() -> None:
    # Same busmap, no aggregate_components → generators only reassigned, not merged.
    res = cluster_model(
        _two_gas_model(),
        n_clusters=99,
        group_by_column="region",
        scenario=SCENARIO,
    )
    assert res["after"]["generators"] == 2
    assert res["after"]["storageUnits"] == 2
    assert res["aggregatedComponents"] == []


# ── Aggregate parallel transmission links (DC corridors) ────────────────────
def _dc_links_model() -> dict[str, list[dict[str, Any]]]:
    """Region model (north {A,B} / south {C,D}) with two parallel DC links
    A→C and B→D that become the same north→south corridor after clustering.
    dc1 additionally carries a p_max_pu series so dynamic merging is
    observable (dc2 falls back to its static 1.0)."""
    m = _region_model()
    snaps = [r["snapshot"] for r in m["snapshots"]]
    m["carriers"] = [{"name": "gas"}, {"name": "DC"}]
    m["links"] = [
        {
            "name": "dc1",
            "bus0": "A",
            "bus1": "C",
            "carrier": "DC",
            "p_nom": 100.0,
            "efficiency": 0.95,
            "marginal_cost": 2.0,
        },
        {
            "name": "dc2",
            "bus0": "B",
            "bus1": "D",
            "carrier": "DC",
            "p_nom": 300.0,
            "efficiency": 0.90,
            "marginal_cost": 4.0,
        },
    ]
    m["links-p_max_pu"] = [
        {"snapshot": snaps[0], "dc1": 0.8},
        {"snapshot": snaps[1], "dc1": 0.6},
    ]
    return m


def test_link_aggregation_merges_parallel_dc_links() -> None:
    res = cluster_model(
        _dc_links_model(),
        n_clusters=99,
        group_by_column="region",
        aggregate_components=["Link"],
        scenario=SCENARIO,
    )
    assert res["aggregatedComponents"] == ["Link"]
    assert res["before"]["links"] == 2
    assert res["after"]["links"] == 1
    net, _ = build_network(res["model"], SCENARIO, {})
    link = net.links.iloc[0]
    # Capacity sums; loss (efficiency) and marginal cost are capacity-weighted:
    # η = 0.25·0.95 + 0.75·0.90 = 0.9125, mc = 0.25·2 + 0.75·4 = 3.5.
    assert float(link["p_nom"]) == pytest.approx(400.0)
    assert float(link["efficiency"]) == pytest.approx(0.9125)
    assert float(link["marginal_cost"]) == pytest.approx(3.5)
    # Dynamic p_max_pu: dc1's series blends with dc2's static 1.0 →
    # 0.25·0.8 + 0.75·1 = 0.95 and 0.25·0.6 + 0.75·1 = 0.90.
    pmax = net.links_t.p_max_pu[net.links.index[0]]
    assert float(pmax.iloc[0]) == pytest.approx(0.95)
    assert float(pmax.iloc[1]) == pytest.approx(0.90)
    json.dumps(res)


def test_link_aggregation_keeps_unset_attributes_unset() -> None:
    # Regression: NaN-default link attributes (p_nom_set, p_set, ramp limits…)
    # must survive the merge as "unset", not collapse to 0.0 — a zero
    # p_nom_set breaks the solve and a zero ramp limit freezes dispatch.
    res = cluster_model(
        _dc_links_model(),
        n_clusters=99,
        group_by_column="region",
        aggregate_components=["Link"],
        scenario=SCENARIO,
    )
    (row,) = res["model"]["links"]
    for attr in ("p_nom_set", "p_set", "ramp_limit_up", "ramp_limit_down"):
        value = row.get(attr)
        assert value is None or value != value, f"{attr} became {value!r}"
    # The rebuilt merged network must actually solve (this is what a fixed
    # p_nom_set of 0.0 broke).
    net, _ = build_network(res["model"], SCENARIO, {})
    status, _cond = net.optimize(solver_name="highs")
    assert status == "ok"


def test_link_aggregation_off_keeps_links_split() -> None:
    res = cluster_model(
        _dc_links_model(),
        n_clusters=99,
        group_by_column="region",
        scenario=SCENARIO,
    )
    assert res["after"]["links"] == 2


def test_link_aggregation_keeps_opposite_directions_apart() -> None:
    # Reverse dc2 (D→B): efficiency applies to bus0→bus1 flow, so a
    # south→north link must not merge with the north→south one.
    m = _dc_links_model()
    m["links"][1]["bus0"], m["links"][1]["bus1"] = "D", "B"
    res = cluster_model(
        m,
        n_clusters=99,
        group_by_column="region",
        aggregate_components=["Link"],
        scenario=SCENARIO,
    )
    assert res["after"]["links"] == 2


def test_link_aggregation_leaves_conversion_links_alone() -> None:
    # Two parallel electrolysis links to a hydrogen bus connect buses of
    # DIFFERENT carriers → not transport, never merged. The DC pair still is.
    m = _dc_links_model()
    m["carriers"] += [{"name": "hydrogen"}, {"name": "electrolysis"}]
    m["buses"].append(
        {"name": "E", "v_nom": 380.0, "x": 4.0, "y": 0.0, "carrier": "hydrogen"}
    )
    m["links"] += [
        {"name": "el1", "bus0": "A", "bus1": "E", "carrier": "electrolysis", "p_nom": 50.0, "efficiency": 0.7},
        {"name": "el2", "bus0": "B", "bus1": "E", "carrier": "electrolysis", "p_nom": 60.0, "efficiency": 0.7},
    ]
    res = cluster_model(
        m,
        n_clusters=99,
        group_by_column="region",
        aggregate_components=["Link"],
        scenario=SCENARIO,
    )
    # DC pair merges to 1; both electrolysis links survive untouched.
    assert res["after"]["links"] == 3
    names = {row["name"] for row in res["model"]["links"]}
    assert {"el1", "el2"} <= names


def test_component_aggregation_all_oneports_json_serialisable() -> None:
    res = cluster_model(
        _two_gas_model(),
        n_clusters=99,
        group_by_column="region",
        aggregate_components=[
            "Generator",
            "StorageUnit",
            "Store",
            "Load",
            "ShuntImpedance",
        ],
        scenario=SCENARIO,
    )
    json.dumps(res)
    net, _ = build_network(res["model"], SCENARIO, {})
    assert len(net.buses) == 2


# ── Reduction must not break capacity expansion ─────────────────────────────
#
# The reduced model REPLACES the working model (the frontend applies it over the
# session), so anything the round-trip mangles is a permanent change to the case
# the user then solves.

_EXPANSION_SCENARIO = {"discountRate": 0.05}


def _extendable_model() -> dict[str, list[dict[str, Any]]]:
    """Region model whose two gas generators are extendable greenfield capacity."""
    m = _two_gas_model()
    for row in m["generators"]:
        row.update(
            {
                "p_nom": 0.0,
                "p_nom_extendable": True,
                "p_nom_max": 500.0,
                "capital_cost": 1_000_000.0,
                "lifetime": 20.0,
            }
        )
    return m


def test_reduction_keeps_capital_cost_as_an_overnight_cost() -> None:
    """CAPEX must survive the round-trip un-annuitised.

    ``build_network`` annuitises ``capital_cost`` for extendable assets, so a
    reduction that serialises the built network back to a workbook used to store
    the ANNUITISED value — and the next run annuitised it again, leaving
    extendable CAPEX at ~AF² (≈0.6% at r=5%, 20 y) of its real value, i.e.
    capacity expansion for free.
    """
    res = cluster_model(
        _extendable_model(),
        n_clusters=99,
        group_by_column="region",
        scenario=_EXPANSION_SCENARIO,
    )
    costs = [float(row["capital_cost"]) for row in res["model"]["generators"]]
    assert costs, "reduced model has no generators"
    for cost in costs:
        assert cost == pytest.approx(1_000_000.0)


def test_reduction_keeps_extendability_when_aggregating_generators() -> None:
    """``p_nom_extendable`` is a bool, and pandas calls bool dtype numeric.

    Merging it through the numeric conflict strategy turned a mixed cluster into
    0.5 and let "zero"/"min"/"default" clear it outright, so the reduced model
    could no longer build anything. PyPSA's own choice for an extendable flag is
    "any" — assert that, for every numeric strategy.
    """
    for strategy in ("mean", "zero", "min", "max", "default"):
        m = _extendable_model()
        # One extendable + one fixed generator on the SAME merged bus and carrier.
        m["generators"][1].update({"p_nom_extendable": False, "p_nom": 200.0})
        res = cluster_model(
            m,
            n_clusters=99,
            group_by_column="region",
            aggregate_components=["Generator"],
            conflict_strategy=strategy,
            scenario=_EXPANSION_SCENARIO,
        )
        merged = res["model"]["generators"]
        assert len(merged) == 1, strategy
        assert merged[0]["p_nom_extendable"] is True, strategy
        # And it still reads back as extendable through the network builder.
        net, _ = build_network(res["model"], _EXPANSION_SCENARIO, {})
        assert bool(net.generators["p_nom_extendable"].iloc[0]) is True, strategy


def test_reduction_preserves_ragnarok_config_sheets() -> None:
    """Pathway / sampling / rolling / scenario / DSL sheets must survive.

    ``network_to_model`` emits only PyPSA components, so these used to vanish —
    and because the reduced model is pushed to the session, a reduce silently
    took a multi-period plan back to single-period and dropped the custom-DSL
    expansion constraints.
    """
    m = _extendable_model()
    m["RAGNAROK_Pathway"] = [{"enabled": True, "snapshotMappingMode": "explicit_period_column"}]
    m["RAGNAROK_PathwayPeriods"] = [
        {"period": 2030, "objective_weight": 1.0, "years_weight": 5.0},
        {"period": 2035, "objective_weight": 1.0, "years_weight": 5.0},
    ]
    m["RAGNAROK_Sampling"] = [{"enabled": True, "blockSize": 24}]
    m["RAGNAROK_Rolling"] = [{"enabled": False}]
    m["RAGNAROK_Scenarios"] = [{"id": "s1", "label": "Base case"}]
    m["RAGNAROK_CustomDSL"] = [{"line": "cap co2 <= 100 Mt"}]
    m["RAGNAROK_CarbonSchedules"] = [{"year": 2030, "price": 50.0}]

    res = cluster_model(
        m, n_clusters=99, group_by_column="region", scenario=_EXPANSION_SCENARIO
    )
    for sheet, rows in m.items():
        if not sheet.startswith("RAGNAROK_"):
            continue
        assert res["model"].get(sheet) == rows, sheet

def test_reduction_keeps_the_full_time_axis_despite_a_run_window() -> None:
    """A run window or sampling must never truncate a TRANSFORM's output.

    `build_network` applies `snapshotStart`/`snapshotEnd`/`snapshotWeight` and
    `samplingConfig` to `network.snapshots`; serialising that back would rewrite the
    user's model with a truncated, downsampled time axis.
    """
    model = _path_model(3)
    full = len(model["snapshots"])
    res = cluster_model(
        model,
        n_clusters=2,
        method="modularity",
        scenario=SCENARIO,
        options={
            "snapshotStart": 0,
            "snapshotEnd": 1,
            "snapshotCount": 1,
            "snapshotWeight": 2,
            "samplingConfig": {"enabled": True, "mode": "blocks", "blockSize": 1},
        },
    )
    assert len(res["model"]["snapshots"]) == full
    assert len(res["model"]["loads-p_set"]) == full


def test_reduction_restores_shape_geometry_with_a_remapped_bus() -> None:
    """PyPSA's clustering drops the `Shape` component; put it back, remapped.

    `shapes` IS a schema component, so `preserved_config_sheets` excludes it by
    design — the geometry needs its own restoration.
    """
    model = _path_model(4)
    model["shapes"] = [
        {"name": "region-a", "component": "Bus", "idx": "A", "geometry": "POINT (0 0)"}
    ]
    res = cluster_model(model, n_clusters=2, method="modularity", scenario=SCENARIO)
    shapes = res["model"].get("shapes")
    assert shapes and shapes[0]["geometry"] == "POINT (0 0)"
    assert shapes[0]["idx"] == res["busmap"]["A"]


def test_reduction_keeps_the_network_sheets_crs_and_the_snapshot_period() -> None:
    """`network` and `snapshots` are components, so the exclusion skips them.

    The network object round-trips only `name`, and the pathway `period` column is
    only re-emitted when the build was multi-period — so both are preserved by name.
    """
    model = _path_model(3)
    model["network"] = [{"name": "orig", "srid": 4326, "crs": "EPSG:4326"}]
    model["snapshots"] = [{**row, "period": 2030} for row in model["snapshots"]]
    res = cluster_model(model, n_clusters=2, method="modularity", scenario=SCENARIO)
    assert res["model"]["network"][0].get("srid") == 4326
    assert all("period" in row for row in res["model"]["snapshots"])


def test_serialized_model_has_no_non_finite_numbers() -> None:
    """`inf` defaults (p_nom_max, lifetime) must not reach the JSON.

    Starlette renders responses with `allow_nan=False`, so a bare `Infinity` 500s
    the endpoint. Dropping the cell is lossless — `build_network` re-applies the
    same PyPSA default.
    """
    net, _ = build_network(_path_model(3), SCENARIO, {})
    assert net.generators["p_nom_max"].iloc[0] == float("inf")  # precondition
    model = network_to_model(net)
    json.dumps(model, allow_nan=False)
    assert "p_nom_max" not in model["generators"][0]
    rebuilt, _ = build_network(model, SCENARIO, {})
    assert rebuilt.generators["p_nom_max"].iloc[0] == float("inf")


# ── Modularity must refuse rather than silently no-op ────────────────────────
#
# Greedy modularity communities are built over the LINE graph only; PyPSA never
# adds links as edges. Regression: a 216-bus Korean grid workbook modelled
# entirely as links "reduced" to 216 singleton clusters — the model came back
# unchanged and the app reported success.

def _link_only_model(n_buses: int = 4) -> dict[str, list[dict[str, Any]]]:
    m = _path_model(n_buses)
    lines = m.pop("lines")
    m["links"] = [
        {"name": f"L{r['name']}", "bus0": r["bus0"], "bus1": r["bus1"],
         "p_nom": 500.0, "efficiency": 0.95}
        for r in lines
    ]
    return m


def test_modularity_refuses_link_only_networks() -> None:
    with pytest.raises(HTTPException) as exc:
        cluster_model(_link_only_model(), n_clusters=2, method="modularity", scenario=SCENARIO)
    assert exc.value.status_code == 400
    assert "no lines" in exc.value.detail
    assert "kmeans" in exc.value.detail


def test_cluster_count_guard_rejects_a_partial_reduction() -> None:
    # The R11-observed failure shape: greedy modularity hands back one singleton
    # community per bus (216 "clusters" for a requested 5). The guard must turn
    # that silent no-op into an explicit 400.
    import pandas as pd

    from backend.component.network.reduction.cluster_model import _require_cluster_count
    singletons = pd.Series({f"b{i}": str(i) for i in range(216)})
    with pytest.raises(HTTPException) as exc:
        _require_cluster_count(singletons, 5)
    assert exc.value.status_code == 400
    assert "216" in exc.value.detail and "5" in exc.value.detail
    # Reaching the target (or better) is not an error.
    _require_cluster_count(pd.Series({"a": "x", "b": "x", "c": "y"}), 2)
    _require_cluster_count(pd.Series({"a": "x", "b": "x"}), 2)


def test_kmeans_still_reduces_link_only_networks() -> None:
    # The error message points link-only models at kmeans — kmeans must in fact
    # work there (it clusters coordinates and ignores topology).
    res = cluster_model(_link_only_model(4), n_clusters=2, method="kmeans", scenario=SCENARIO)
    assert res["after"]["buses"] == 2


def test_an_unknown_choice_is_refused_with_the_ones_there_are() -> None:
    with pytest.raises(HTTPException, match=r"average.*mean, max, min, zero, default"):
        cluster_model(_path_model(4), n_clusters=2, conflict_strategy="average", scenario=SCENARIO)
    with pytest.raises(HTTPException, match=r"Turbine.*Generator"):
        cluster_model(_path_model(4), n_clusters=2, aggregate_components=["Turbine"], scenario=SCENARIO)
