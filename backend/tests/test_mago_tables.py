"""The power pack's input tables (``backend.mago.tables``), and the fixture the pack tests its load flow on.

The case is a hand-made network of no country: three 380 kV buses in a ring with unequal reactances, a
110 kV bus behind a transformer, wind in the west, gas in the east, load in the south and in the town.
``fixtures/mago_power/ring4.json`` holds its input tables, a balanced dispatch and the flows PyPSA's
linear power flow (``n.lpf()``) gives for it: the invariant a PTDF built from the tables must reproduce.

Regenerate the fixture with ``python -m backend.tests.test_mago_tables``.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pypsa
import pytest

from backend.mago import tables as mago_tables
from backend.mago.tables import input_tables
from backend.pypsa.network import build_network

FIXTURE = Path(__file__).parent / "fixtures" / "mago_power" / "ring4.json"
SNAPS = [f"2030-01-01T0{h}:00:00" for h in range(4)]
OPTIONS: dict[str, Any] = {"snapshotStart": 0, "snapshotCount": len(SNAPS), "snapshotWeight": 1.0}
WIND = [0.9, 0.5, 0.2, 0.0]
CARBON_PRICE = 30.0


def _ring4() -> dict[str, list[dict[str, Any]]]:
    return {
        "buses": [
            {"name": "west", "carrier": "AC", "v_nom": 380.0},
            {"name": "east", "carrier": "AC", "v_nom": 380.0},
            {"name": "south", "carrier": "AC", "v_nom": 380.0},
            {"name": "town", "carrier": "AC", "v_nom": 110.0},
        ],
        "carriers": [{"name": "wind"}, {"name": "gas", "co2_emissions": 0.2}, {"name": "AC"}],
        "snapshots": [{"snapshot": s} for s in SNAPS],
        "lines": [
            {"name": "WE", "bus0": "west", "bus1": "east", "x": 12.0, "r": 0.0, "s_nom": 1500.0},
            {"name": "ES", "bus0": "east", "bus1": "south", "x": 8.0, "r": 0.0, "s_nom": 1500.0},
            {"name": "WS", "bus0": "west", "bus1": "south", "x": 20.0, "r": 0.0, "s_nom": 1500.0},
        ],
        "transformers": [
            {"name": "T1", "bus0": "south", "bus1": "town", "x": 0.1, "r": 0.0, "s_nom": 500.0},
        ],
        "loads": [{"name": "Ls", "bus": "south"}, {"name": "Lt", "bus": "town"}],
        "loads-p_set": [{"snapshot": s, "Ls": 400.0 + 40 * i, "Lt": 150.0 - 20 * i} for i, s in enumerate(SNAPS)],
        "generators": [
            {"name": "wind", "bus": "west", "carrier": "wind", "p_nom": 600.0, "marginal_cost": 0.0, "owner": "A"},
            {"name": "gas", "bus": "east", "carrier": "gas", "p_nom": 800.0, "marginal_cost": 50.0,
             "efficiency": 0.5, "owner": "B"},
        ],
        "generators-p_max_pu": [{"snapshot": s, "wind": WIND[i]} for i, s in enumerate(SNAPS)],
    }


def _network(carbon_price: float = CARBON_PRICE) -> tuple[pypsa.Network, dict[str, list[dict[str, Any]]]]:
    model = _ring4()
    n, _ = build_network(copy.deepcopy(model), {"discountRate": 0.0, "carbonPrice": carbon_price}, dict(OPTIONS))
    return n, model


def _by_name(table: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["name"]: r for r in table}


def fixture() -> dict[str, Any]:
    """The ring's input tables, a balanced dispatch, and the linear power flow of that dispatch."""
    n, model = _network()
    tables = input_tables(n, model=model)
    load = n.get_switchable_as_dense("Load", "p_set")
    wind = n.get_switchable_as_dense("Generator", "p_max_pu")["wind"] * 600.0
    n.generators_t.p_set = pd.DataFrame({"wind": wind, "gas": load.sum(axis=1) - wind}, index=n.snapshots)
    n.lpf()
    labels = [r["snapshot"] for r in tables["snapshots"]]

    def wide(frame: pd.DataFrame) -> list[dict[str, Any]]:
        return [{"snapshot": labels[t], **{str(c): float(frame.iloc[t][c]) for c in frame.columns}}
                for t in range(len(labels))]

    return {
        "about": "A hand-made four-bus network (no country). 'tables' is the power pack's input; 'dispatch' a "
                 "balanced generator dispatch (MW); 'flows' the active power at bus0 of every branch (MW) from "
                 "PyPSA's linear power flow n.lpf() for that dispatch and the tables' loads.",
        "pypsa": pypsa.__version__,
        "tables": tables,
        "dispatch": wide(n.generators_t.p_set),
        "flows": {"lines": wide(n.lines_t.p0), "transformers": wide(n.transformers_t.p0)},
    }


def test_static_tables_are_in_pypsa_words_without_placeholders() -> None:
    n, model = _network()
    t = input_tables(n, model=model)
    assert [b["name"] for b in t["buses"]] == ["west", "east", "south", "town"]
    assert set(t["lines"][0]) == {"name", "bus0", "bus1", "s_nom", "reactance"}
    assert [r["name"] for r in t["transformers"]] == ["T1"]
    gens = _by_name(t["generators"])
    assert set(gens["gas"]) == {"name", "bus", "owner", "carrier", "p_nom", "marginal_cost", "emission"}
    assert gens["gas"]["owner"] == "B" and gens["wind"]["bus"] == "west"
    assert "fuels" not in t and "profiles" not in t and "storage_units" not in t


def test_reactance_is_per_unit_on_the_network_base() -> None:
    n, model = _network()
    t = input_tables(n, model=model)
    # x_pu = x / v_nom^2 for a line (S_base 1 MVA); x / s_nom for a transformer.
    np.testing.assert_allclose(_by_name(t["lines"])["WE"]["reactance"], 12.0 / 380.0**2, rtol=1e-12)
    np.testing.assert_allclose(_by_name(t["transformers"])["T1"]["reactance"], 0.1 / 500.0, rtol=1e-12)


def test_marginal_cost_has_no_carbon_adder_and_the_price_goes_apart() -> None:
    n, model = _network()
    t = input_tables(n, model=model)
    gens = _by_name(t["generators"])
    assert gens["gas"]["marginal_cost"] == 50.0
    np.testing.assert_allclose(gens["gas"]["emission"], 0.2 / 0.5, rtol=1e-12)
    assert gens["wind"]["emission"] == 0.0
    assert {"name": "carbon_price", "value": CARBON_PRICE} in t["parameters"]
    assert "carbon_price" not in t


def test_no_carbon_price_sends_no_carbon_parameter() -> None:
    n, model = _network(carbon_price=0.0)
    assert "carbon_price" not in {p["name"] for p in input_tables(n, model=model)["parameters"]}


def test_price_floor_goes_as_given() -> None:
    n, model = _network()
    t = input_tables(n, model=model, config={"priceFloor": 5.0})
    assert {"name": "price_floor", "value": 5.0} in t["parameters"]


def test_wide_tables_hold_only_the_varying_elements() -> None:
    n, model = _network()
    t = input_tables(n, model=model)
    assert [set(r) for r in t["generators_t.p_max_pu"]] == [{"snapshot", "wind"}] * 4
    assert [r["wind"] for r in t["generators_t.p_max_pu"]] == WIND
    assert [r["Ls"] for r in t["loads_t.p_set"]] == [400.0, 440.0, 480.0, 520.0]
    assert "generators_t.marginal_cost" not in t
    assert [r["p_set"] for r in t["loads"]] == [None, None]
    assert [r["snapshot"] for r in t["loads_t.p_set"]] == [r["snapshot"] for r in t["snapshots"]]
    assert [r["weight"] for r in t["snapshots"]] == [1.0] * 4


def test_a_cost_series_goes_wide_without_carbon_and_blanks_the_static_cost() -> None:
    model = _ring4()
    model["generators-marginal_cost"] = [{"snapshot": s, "gas": 50.0 + 5 * i} for i, s in enumerate(SNAPS)]
    n, _ = build_network(copy.deepcopy(model), {"discountRate": 0.0, "carbonPrice": CARBON_PRICE}, dict(OPTIONS))
    t = input_tables(n, model=model)
    assert [r["gas"] for r in t["generators_t.marginal_cost"]] == [50.0, 55.0, 60.0, 65.0]
    assert set(t["generators_t.marginal_cost"][0]) == {"snapshot", "gas"}
    gens = _by_name(t["generators"])
    assert gens["gas"]["marginal_cost"] is None and gens["wind"]["marginal_cost"] == 0.0


def test_wide_tables_split_past_the_column_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mago_tables, "MAX_COLUMNS", 1)
    n, model = _network()
    t = input_tables(n, model=model)
    assert set(t["loads_t.p_set"][0]) == {"snapshot", "Ls"}
    assert set(t["loads_t.p_set.2"][0]) == {"snapshot", "Lt"}


def test_market_rules_default_and_preset() -> None:
    n, model = _network()
    assert input_tables(n, model=model)["market_rules"] == [
        {"rule": "offer_at_cost", "values": None, "source": "assumed"},
        {"rule": "clear_merit_order", "values": None, "source": "assumed"},
    ]
    preset = [{"rule": "pay_capacity", "values": "capacity_price", "source": "preset"}, {"rule": "redispatch"}]
    values = [{"carrier": "gas", "value": 1.0, "unit": "$/MW/h"}]
    tables = input_tables(n, model=model, market_rules=preset, config={"marketTables": {"capacity_price": values}})
    assert tables["capacity_price"] == values
    assert {"name": "redispatch_tolerance", "value": 0.001} in tables["parameters"]
    assert tables["market_rules"] == [
        {"rule": "pay_capacity", "values": "capacity_price", "source": "preset"},
        {"rule": "redispatch", "values": None, "source": None},
    ]


def test_lines_between_dc_buses_go_by_their_resistance_as_in_pypsa() -> None:
    """A ring of DC buses: the flows PyPSA gives for it follow from the tables' reactance column."""
    n = pypsa.Network(snapshots=[0])
    for b in "ABC":
        n.add("Bus", b, carrier="DC", v_nom=100.0)
    for name, ends, r in (("AB", "AB", 1.0), ("BC", "BC", 2.0), ("AC", "AC", 5.0)):
        n.add("Line", name, bus0=ends[0], bus1=ends[1], r=r, x=7.0, s_nom=100.0)
    n.add("Generator", "g", bus="A", p_nom=100.0, p_set=80.0)
    n.add("Load", "d", bus="C", p_set=80.0)
    react = {k: v["reactance"] for k, v in _by_name(input_tables(n)["lines"]).items()}
    n.lpf()
    straight = (react["AB"] + react["BC"]) / sum(react.values()) * 80.0
    assert float(n.lines_t.p0["AC"].iloc[0]) == pytest.approx(straight)


@pytest.mark.parametrize("name", ["links", "links.2", "links_t.p_max_pu", "storage_units_t.inflow.3", "carbon_price"])
def test_a_rules_table_takes_no_name_of_the_networks(name: str) -> None:
    n, model = _network()
    with pytest.raises(mago_tables.MagoUnsupported, match="another"):
        input_tables(n, model=model, market_rules=[{"rule": "pay_capacity", "values": name}], config={"marketTables": {name: []}})


def test_fixture_file_is_what_the_code_gives() -> None:
    stored = json.loads(FIXTURE.read_text(encoding="utf-8"))
    fresh = json.loads(json.dumps(fixture()))
    assert stored["tables"] == fresh["tables"]
    for kind in ("lines", "transformers"):
        for a, b in zip(stored["flows"][kind], fresh["flows"][kind], strict=True):
            assert a.keys() == b.keys()
            np.testing.assert_allclose([a[k] for k in a if k != "snapshot"], [b[k] for k in b if k != "snapshot"],
                                       rtol=1e-9, atol=1e-9)


def test_fixture_flows_balance_at_every_bus() -> None:
    """Kirchhoff's current law, by hand: injection at a bus = flow out on its branches."""
    f = json.loads(FIXTURE.read_text(encoding="utf-8"))
    t = f["tables"]
    for i in range(len(SNAPS)):
        inj = dict.fromkeys(("west", "east", "south", "town"), 0.0)
        for g in t["generators"]:
            inj[g["bus"]] += f["dispatch"][i][g["name"]]
        for load in t["loads"]:
            inj[load["bus"]] -= t["loads_t.p_set"][i][load["name"]]
        for kind in ("lines", "transformers"):
            for br in t[kind]:
                flow = f["flows"][kind][i][br["name"]]
                inj[br["bus0"]] -= flow
                inj[br["bus1"]] += flow
        np.testing.assert_allclose(list(inj.values()), 0.0, atol=1e-6)


if __name__ == "__main__":
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(fixture(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(FIXTURE)
