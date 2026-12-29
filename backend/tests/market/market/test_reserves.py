"""In-solve operating-reserve (spinning reserve) co-optimization.

Pins:
    1. Requirement met + headroom respected on every snapshot.
    2. A reserveCost > 0 makes the reserve requirement a genuine opportunity
       cost — the requirement dual is exactly reserveCost, and total system
       cost with reserve is >= the no-reserve baseline.
    3. ``providers="thermal"`` excludes a solar generator from the reserve
       pool (its r == 0 at every snapshot).
    4. Disabled config is a strict parity no-op: no ``Generator-r`` variable,
       identical dispatch/objective to a run with no reserveConfig at all.
    5. Rolling horizon: provision covers every snapshot across every window,
       not just the last one solved (the "prove the windows ran" trap —
       n.model is rebuilt per window, so provision must be read from the
       persistent n.generators_t.r, not from n.model directly).
"""
from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi import HTTPException

from backend.market.market.reserves import reserves
from backend.run.engine.results import run_pypsa

SCENARIO = {"discountRate": 0.0, "carbonPrice": 0.0}


def _two_gen_model(load_mw: float = 120.0, n_snaps: int = 2) -> dict[str, list[dict[str, Any]]]:
    """1 bus; cheap 100 MW @ EUR10 + peaker 100 MW @ EUR80; flat load."""
    snaps = [f"2025-01-01T{h:02d}:00:00" for h in range(n_snaps)]
    return {
        "buses": [{"name": "b0", "v_nom": 1.0}],
        "carriers": [
            {"name": "gas", "co2_emissions": 0.4},
            {"name": "coal", "co2_emissions": 0.9},
        ],
        "snapshots": [{"snapshot": s} for s in snaps],
        "generators": [
            {"name": "cheap", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0},
            {"name": "peaker", "bus": "b0", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 80.0},
        ],
        "loads": [{"name": "load", "bus": "b0", "p_set": load_mw}],
        "loads-p_set": [{"snapshot": s, "load": load_mw} for s in snaps],
    }


def _solar_thermal_model(load_mw: float = 120.0, n_snaps: int = 2) -> dict[str, list[dict[str, Any]]]:
    """1 bus; solar (free, capped) + cheap gas + peaker coal; flat load."""
    snaps = [f"2025-01-01T{h:02d}:00:00" for h in range(n_snaps)]
    return {
        "buses": [{"name": "b0", "v_nom": 1.0}],
        "carriers": [
            {"name": "solar"},
            {"name": "gas", "co2_emissions": 0.4},
            {"name": "coal", "co2_emissions": 0.9},
        ],
        "snapshots": [{"snapshot": s} for s in snaps],
        "generators": [
            {"name": "solar1", "bus": "b0", "carrier": "solar", "p_nom": 40.0, "marginal_cost": 0.0},
            {"name": "cheap", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0},
            {"name": "peaker", "bus": "b0", "carrier": "coal", "p_nom": 100.0, "marginal_cost": 80.0},
        ],
        "loads": [{"name": "load", "bus": "b0", "p_set": load_mw}],
        "loads-p_set": [{"snapshot": s, "load": load_mw} for s in snaps],
    }


# ── 1. Requirement met + headroom respected ─────────────────────────────────


def test_reserve_requirement_met_and_headroom_respected() -> None:
    model = _two_gen_model(load_mw=120.0)
    options = {
        "reserveConfig": {
            "enabled": True,
            "requirementType": "fraction",
            "fraction": 0.1,
            "providers": "all",
            "reserveCost": 0.0,
        }
    }
    result = run_pypsa(model, SCENARIO, options)
    reserve = result["reserve"]
    assert reserve["enabled"] is True
    assert reserve["requirementType"] == "fraction"

    req_by_label = {row["label"]: row["value"] for row in reserve["requirementMwSeries"]}
    prov_by_label = {row["label"]: row["value"] for row in reserve["providedMwSeries"]}
    # fraction 0.1 * load 120 == 12 MW at every snapshot.
    for label, req in req_by_label.items():
        assert abs(req - 12.0) < 1e-6
        assert prov_by_label[label] >= req - 1e-6

    # Headroom: p_g + r_g <= p_nom_g * p_max_pu_g,t at every snapshot, for
    # every generator (dispatch + reserve provision).
    gen_dispatch = {
        row["name"]: row for row in result["generatorEnergy"]
    }
    assert set(gen_dispatch) == {"cheap", "peaker"}
    by_gen_reserve = {row["name"]: row["meanReserveMw"] for row in reserve["byGenerator"]}
    p_nom = {"cheap": 100.0, "peaker": 100.0}
    # Use the raw per-snapshot dispatch/reserve series via generatorDispatchSeries
    # and byGenerator's mean reserve (constant across snapshots in this model
    # since load and requirement are flat).
    for gen, cap in p_nom.items():
        r = by_gen_reserve.get(gen, 0.0)
        # Reconstruct dispatch from the dispatch series (flat load -> flat dispatch).
        disp_rows = [
            row["values"].get(gen, 0.0) for row in result["generatorDispatchSeries"]
        ]
        for disp in disp_rows:
            assert disp + r <= cap + 1e-6, f"{gen}: p={disp} + r={r} exceeds p_nom={cap}"


# ── 2. Reserve cost creates a genuine opportunity cost / positive price ─────


def test_reserve_cost_creates_positive_price_and_raises_system_cost() -> None:
    model = _two_gen_model(load_mw=120.0, n_snaps=1)
    reserve_cost = 3.0
    options_with_reserve = {
        "reserveConfig": {
            "enabled": True,
            "requirementType": "fraction",
            "fraction": 0.1,
            "providers": "all",
            "reserveCost": reserve_cost,
        }
    }
    options_baseline: dict[str, Any] = {}

    result_reserve = run_pypsa(model, SCENARIO, options_with_reserve)
    result_baseline = run_pypsa(model, SCENARIO, options_baseline)

    reserve = result_reserve["reserve"]
    assert reserve["enabled"] is True
    price_values = [row["value"] for row in reserve["priceSeries"]]
    assert price_values, "expected a non-empty price series for an LP solve"
    for price in price_values:
        assert price >= -1e-6
    # With reserveCost added straight into the objective, the shadow price of
    # the requirement equals reserveCost exactly (r has no other cost driver
    # in this toy network, so the LP holds r at the requirement with dual ==
    # marginal cost of relaxing it by 1 MW == reserveCost).
    assert max(price_values) > 0.0
    for price in price_values:
        assert abs(price - reserve_cost) < 1e-4

    # Total system cost with reserve (dispatch cost + reserveCost * reserve) is
    # at least the no-reserve baseline's dispatch cost — the reserve product
    # is never free once it has an explicit price.
    def _total_dispatch_cost(result: dict[str, Any]) -> float:
        return sum(row["value"] for row in result["costBreakdown"])

    baseline_cost = _total_dispatch_cost(result_baseline)
    mean_provided_mw = sum(row["value"] for row in reserve["providedMwSeries"]) / len(
        reserve["providedMwSeries"]
    )
    reserve_line_cost = reserve_cost * mean_provided_mw
    assert reserve_line_cost > 0.0
    total_cost_with_reserve = _total_dispatch_cost(result_reserve) + reserve_line_cost
    assert total_cost_with_reserve >= baseline_cost - 1e-6


# ── 3. providers="thermal" excludes solar from the reserve pool ────────────


def test_thermal_providers_excludes_solar() -> None:
    model = _solar_thermal_model(load_mw=120.0)
    options = {
        "reserveConfig": {
            "enabled": True,
            "requirementType": "fraction",
            "fraction": 0.1,
            "providers": "thermal",
            "reserveCost": 0.0,
        }
    }
    result = run_pypsa(model, SCENARIO, options)
    reserve = result["reserve"]
    assert reserve["enabled"] is True
    by_gen = {row["name"]: row["meanReserveMw"] for row in reserve["byGenerator"]}
    assert "solar1" not in by_gen
    by_carrier = {row["label"] for row in reserve["byCarrier"]}
    assert "solar" not in by_carrier


# ── 4. Disabled config is a strict no-op ────────────────────────────────────


def test_disabled_reserve_config_is_a_parity_noop() -> None:
    model = _two_gen_model(load_mw=120.0)
    result_disabled = run_pypsa(
        model, SCENARIO, {"reserveConfig": {"enabled": False, "fraction": 0.5}}
    )
    result_absent = run_pypsa(model, SCENARIO, {})

    assert result_disabled["reserve"]["enabled"] is False
    assert result_disabled["reserve"]["requirementMwSeries"] == []
    assert result_disabled["reserve"]["priceSeries"] == []

    # Dispatch/cost identical whether reserveConfig is explicitly disabled or
    # simply absent from options.
    assert result_disabled["summary"] == result_absent["summary"]
    assert result_disabled["dispatchSeries"] == result_absent["dispatchSeries"]
    assert result_disabled["costBreakdown"] == result_absent["costBreakdown"]


# ── 5. Rolling horizon: provision spans every window, not just the last ────


def test_rolling_horizon_reserve_provision_covers_every_window() -> None:
    """8 snapshots solved as 2 rolling-horizon windows of 4. n.model is rebuilt
    from scratch for each window's extra_functionality call, so a naive
    ``n.model["Generator-r"].solution`` read would only ever see the LAST
    window (snapshots 4-7) and silently zero-fill the rest. Provision must
    come from n.generators_t.r, which PyPSA persists across windows."""
    model = _two_gen_model(load_mw=120.0, n_snaps=8)
    options = {
        "reserveConfig": {
            "enabled": True,
            "requirementType": "fraction",
            "fraction": 0.1,
            "providers": "all",
            "reserveCost": 0.0,
        },
        "rollingConfig": {"enabled": True, "horizonSnapshots": 4, "overlapSnapshots": 0},
    }
    result = run_pypsa(model, SCENARIO, options)
    reserve = result["reserve"]
    assert reserve["enabled"] is True
    assert len(reserve["requirementMwSeries"]) == 8
    assert len(reserve["providedMwSeries"]) == 8
    # Every snapshot (both windows) must satisfy the requirement — including
    # the FIRST window (snapshots 0-3), which a model-only read would miss.
    for req_row, prov_row in zip(reserve["requirementMwSeries"], reserve["providedMwSeries"]):
        assert req_row["label"] == prov_row["label"]
        assert prov_row["value"] >= req_row["value"] - 1e-6, (
            f"snapshot {req_row['label']}: provided {prov_row['value']} < "
            f"required {req_row['value']} — window not solved with reserves?"
        )


# ── 6. largestUnit keys to installed capacity, consistently (review fix) ──────

def test_largest_unit_uses_the_capacity_built_not_pnom_max() -> None:
    """The N-1 'largest unit' requirement keys to the largest unit that stands after the solve, identically in the
    constraint and the reported series — not an extendable unit's p_nom_max (which balloons the requirement)."""
    model = {
        "buses": [{"name": "b0", "v_nom": 1.0}],
        "carriers": [{"name": "gas", "co2_emissions": 0.4}],
        "snapshots": [{"snapshot": "2025-01-01T00:00:00"}, {"snapshot": "2025-01-01T01:00:00"}],
        "generators": [
            {"name": "g1", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 10.0},
            {"name": "g2", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 20.0},
            {"name": "g3", "bus": "b0", "carrier": "gas", "p_nom": 100.0, "marginal_cost": 30.0},
            # Extendable with a large buildable ceiling — must NOT set the target.
            {"name": "flex", "bus": "b0", "carrier": "gas", "p_nom": 10.0, "p_nom_extendable": True,
             "p_nom_max": 500.0, "marginal_cost": 15.0, "capital_cost": 1000.0},
        ],
        "loads": [{"name": "load", "bus": "b0", "p_set": 60.0}],
        "loads-p_set": [{"snapshot": "2025-01-01T00:00:00", "load": 60.0},
                        {"snapshot": "2025-01-01T01:00:00", "load": 60.0}],
    }
    options = {
        "snapshotStart": 0, "snapshotEnd": 2, "snapshotWeight": 1,
        "reserveConfig": {"enabled": True, "requirementType": "largestUnit", "providers": "all", "reserveCost": 0.0},
    }
    result = run_pypsa(model, SCENARIO, options)  # must be feasible (no p_nom_max blow-up)
    reserve = result["reserve"]
    # Largest installed unit = 100 MW; requirement is that at every snapshot.
    for row in reserve["requirementMwSeries"]:
        assert abs(row["value"] - 100.0) < 1e-6, f"requirement {row['value']} != 100 (installed largest)"
    # Provision meets it, and the enforced==reported invariant holds.
    for req_row, prov_row in zip(reserve["requirementMwSeries"], reserve["providedMwSeries"]):
        assert prov_row["value"] >= req_row["value"] - 1e-6


# ── 7. reserve + stochastic is rejected with a clear error (review fix) ───────

def test_reserve_with_stochastic_is_rejected() -> None:
    model = _two_gen_model(load_mw=60.0)
    options = {
        "snapshotStart": 0, "snapshotEnd": 2, "snapshotWeight": 1,
        "reserveConfig": {"enabled": True, "requirementType": "fraction", "fraction": 0.1, "providers": "all"},
        "stochasticConfig": {"enabled": True, "scenarios": [
            {"name": "s1", "weight": 0.5}, {"name": "s2", "weight": 0.5},
        ]},
    }
    with pytest.raises(Exception) as exc:
        run_pypsa(model, SCENARIO, options)
    assert "reserve" in str(exc.value).lower()


# ── 8. Fixed MW requirement, spinning rule, provider selector, unit ceiling, storage units ──
#
# One bus, load 90 MW, cheap 100 MW @ 10 and peaker 100 MW @ 80. Without reserve: cheap 90, peaker 0.
# Each case below has a closed-form dispatch, worked out in its docstring.


def _dispatch(result: dict[str, Any], gen: str) -> list[float]:
    return [float(row["values"].get(gen, 0.0)) for row in result["generatorDispatchSeries"]]


def _reserve(result: dict[str, Any]) -> dict[str, float]:
    return {row["name"]: float(row["meanReserveMw"]) for row in result["reserve"]["byGenerator"]}


def _fixed(**extra: Any) -> dict[str, Any]:
    return {"reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 30.0, "providers": "all",
                              "reserveCost": 0.0, **extra}}


def test_fixed_requirement_is_the_mw_given() -> None:
    """requirementType fixed: R_t = requirementMw at every snapshot, whatever the load."""
    result = run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, _fixed())
    reserve = result["reserve"]
    assert reserve["requirementType"] == "fixed"
    assert [row["value"] for row in reserve["requirementMwSeries"]] == [30.0, 30.0]
    assert all(row["value"] >= 30.0 - 1e-6 for row in reserve["providedMwSeries"])
    # An idle peaker may hold it all: dispatch is the no-reserve one.
    assert all(abs(p - 90.0) < 1e-6 for p in _dispatch(result, "cheap"))
    assert all(abs(p) < 1e-6 for p in _dispatch(result, "peaker"))


def test_requirement_mw_adds_to_the_fraction() -> None:
    """fraction 10 % of 90 MW + 30 MW fixed = 39 MW."""
    options = {"reserveConfig": {"enabled": True, "requirementType": "fraction", "fraction": 0.1, "requirementMw": 30.0}}
    result = run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, options)
    assert all(abs(row["value"] - 39.0) < 1e-6 for row in result["reserve"]["requirementMwSeries"])


def test_spinning_rule_keeps_the_peaker_running() -> None:
    """Spinning, m = 0.5, so r <= p and p + r <= 100 for each unit; R = 30 MW.

    With the peaker at x MW: cheap = 90 - x holds min(90 - x, 10 + x), the peaker holds min(x, 100 - x) = x.
    (10 + x) + x >= 30 gives x >= 10, and the peaker is the dear unit, so x = 10: cheap 80 (20 MW reserve),
    peaker 10 (10 MW reserve). An idle peaker holds nothing.
    """
    result = run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, _fixed(spinning=True, minStableLoad=0.5))
    assert all(abs(p - 80.0) < 1e-5 for p in _dispatch(result, "cheap"))
    assert all(abs(p - 10.0) < 1e-5 for p in _dispatch(result, "peaker"))
    held = _reserve(result)
    assert abs(held["cheap"] - 20.0) < 1e-5 and abs(held["peaker"] - 10.0) < 1e-5


def test_spinning_min_load_column_overrides_the_default() -> None:
    """The peaker's own reserve_min_load_pu = 0.8 gives it r <= 0.25 p; the cheap unit keeps m = 0.5 (r <= p).

    cheap = 90 - x holds min(90 - x, 10 + x); the peaker holds 0.25 x. (10 + x) + 0.25 x >= 30 gives x >= 16.
    """
    model = _two_gen_model(load_mw=90.0)
    model["generators"][1]["reserve_min_load_pu"] = 0.8
    result = run_pypsa(model, SCENARIO, _fixed(spinning=True, minStableLoad=0.5))
    assert all(abs(p - 16.0) < 1e-5 for p in _dispatch(result, "peaker"))
    assert all(abs(p - 74.0) < 1e-5 for p in _dispatch(result, "cheap"))


def test_spinning_uses_the_status_of_a_committable_unit() -> None:
    """A committable peaker with p_min_pu 0.5 (binary status u): p >= 50 u and p + r <= 100 u.

    u = 0 leaves the cheap unit alone at 90 MW, where r <= min(90, 10) = 10 < 30: infeasible. So u = 1 and the
    peaker runs at its minimum 50 MW; cheap 40 MW holds the 30 MW.
    """
    model = _two_gen_model(load_mw=90.0)
    model["generators"][1].update({"committable": True, "p_min_pu": 0.5})
    result = run_pypsa(model, SCENARIO, _fixed(spinning=True, minStableLoad=0.5))
    assert all(abs(p - 50.0) < 1e-4 for p in _dispatch(result, "peaker"))
    assert all(abs(p - 40.0) < 1e-4 for p in _dispatch(result, "cheap"))
    # An on/off variable leaves the run without shadow prices: that is not a price of 0.
    shown = {row["label"]: row["value"] for row in result["reserve"]["summary"]}
    assert shown["Mean reserve price"] == shown["Scarcity hours"] == "not reported"


def test_provider_selector_names_the_units_that_hold_reserve() -> None:
    """fuel=coal: only the peaker (sheet column fuel) is in the pool; it holds all 30 MW, idle."""
    model = _two_gen_model(load_mw=90.0)
    model["generators"][0]["fuel"] = "lng"
    model["generators"][1]["fuel"] = "coal"
    result = run_pypsa(model, SCENARIO, _fixed(providerSelector="fuel=coal"))
    held = _reserve(result)
    assert set(held) == {"peaker"}
    assert abs(held["peaker"] - 30.0) < 1e-6


def test_unit_ceiling_caps_what_one_unit_holds() -> None:
    """reserve_max_pu 0.1 on the peaker: r_peaker <= 10 MW, so cheap holds 20 MW and runs at 80; peaker 10."""
    model = _two_gen_model(load_mw=90.0)
    model["generators"][1]["reserve_max_pu"] = 0.1
    result = run_pypsa(model, SCENARIO, _fixed())
    assert all(abs(p - 80.0) < 1e-5 for p in _dispatch(result, "cheap"))
    assert all(abs(p - 10.0) < 1e-5 for p in _dispatch(result, "peaker"))
    assert _reserve(result)["peaker"] <= 10.0 + 1e-6


def _with_storage(soc_mwh: float) -> dict[str, list[dict[str, Any]]]:
    """A 50 MW store that cannot charge (p_min_pu 0), so its energy is what it starts with."""
    model = _two_gen_model(load_mw=90.0)
    model["carriers"].append({"name": "phs"})
    model["storage_units"] = [{"name": "phs1", "bus": "b0", "carrier": "phs", "p_nom": 50.0, "max_hours": 4.0,
                               "state_of_charge_initial": soc_mwh, "marginal_cost": 500.0, "p_min_pu": 0.0}]
    return model


def test_storage_unit_holds_reserve_from_standstill() -> None:
    """Spinning, m = 0.5, R = 30 MW, a 50 MW store holding 100 MWh: cheap at 90 holds 10 MW, the store the other
    20 MW without discharging, so the peaker stays off (it ran at 10 MW without the store)."""
    result = run_pypsa(_with_storage(100.0), SCENARIO, _fixed(spinning=True, minStableLoad=0.5, includeStorageUnits=True, reserveDurationHours=1))
    assert all(abs(p) < 1e-5 for p in _dispatch(result, "peaker"))
    assert all(abs(p - 90.0) < 1e-5 for p in _dispatch(result, "cheap"))
    held = _reserve(result)
    assert held["phs1"] >= 20.0 - 1e-5
    assert any(row["label"] == "phs" for row in result["reserve"]["byCarrier"])


def test_storage_reserve_is_bounded_by_stored_energy() -> None:
    """The store holds 12 MWh, cannot charge, and the reserve must last 1 h: r_phs <= 12 MW. cheap = 90 - x holds
    10 + x, the peaker x: (10 + x) + x + 12 >= 30 gives x = 4."""
    result = run_pypsa(_with_storage(12.0), SCENARIO, _fixed(spinning=True, minStableLoad=0.5, includeStorageUnits=True, reserveDurationHours=1))
    assert _reserve(result)["phs1"] <= 12.0 + 1e-5
    assert all(abs(p - 4.0) < 1e-4 for p in _dispatch(result, "peaker"))


def test_bad_reserve_plan_is_refused() -> None:

    model = _two_gen_model(load_mw=90.0)
    for bad in (
        {"requirementType": "fixed"},  # fixed with no MW
        {"requirementType": "fixed", "requirementMw": -5},
        {"requirementType": "fixed", "requirementMw": 30, "spinning": True},  # spinning with no minimum stable load
        {"requirementType": "fixed", "requirementMw": 30, "spinning": True, "minStableLoad": 1.2},
        {"requirementType": "fixed", "requirementMw": 30, "providerSelector": "coal"},  # not column=value
        {"requirementType": "nonsense"},
    ):
        with pytest.raises(Exception) as exc:
            run_pypsa(model, SCENARIO, {"reserveConfig": {"enabled": True, **bad}})
        assert "reserveconfig" in str(getattr(exc.value, "detail", exc.value)).lower(), bad


# ── 9. A reserve that cannot be added stops the run ──────────────────────────


@pytest.mark.parametrize("options", [{}, {"rollingConfig": {"enabled": True, "horizonSnapshots": 1, "overlapSnapshots": 0}}])
def test_an_error_while_the_reserve_is_added_stops_the_run(monkeypatch: pytest.MonkeyPatch, options: dict[str, Any]) -> None:
    def boom(*args: Any) -> None:
        raise RuntimeError("caused on purpose")

    monkeypatch.setattr(reserves, "requirement_series", boom)
    with pytest.raises(HTTPException, match=r"could not be added.*stopped rather than solved without it: caused on purpose"):
        run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, {**_fixed(), **options})


@pytest.mark.parametrize(("config", "column", "why"), [
    ({"providerSelector": "carrier=nuclear"}, {}, "no generator of this run can hold it"),
    ({}, {"reserve_max_pu": -0.1}, "reserve_max_pu must be >= 0 for peaker"),
    ({}, {"reserve_max_pu": "ten"}, "reserve_max_pu is not a number for peaker"),
    ({"spinning": True, "minStableLoad": 0.5}, {"reserve_min_load_pu": 1.5}, "reserve_min_load_pu must be in (0, 1) for peaker"),
    ({"fraction": "a tenth"}, {}, "must be numbers"),
    ({"reserveCost": -1}, {}, "reserveCost must be a finite number >= 0"),
])
def test_a_reserve_rule_that_cannot_be_obeyed_stops_the_run(config: dict[str, Any], column: dict[str, Any], why: str) -> None:
    model = _two_gen_model(load_mw=90.0)
    model["generators"][1].update(column)
    with pytest.raises(HTTPException, match=re.escape(why)):
        run_pypsa(model, SCENARIO, _fixed(**config))


# ── 10. Shortfall price: s >= 0, sum r + s >= R, penalty = price x hours x s ──


def _short(result: dict[str, Any]) -> list[float]:
    return [row["value"] for row in result["reserve"]["shortfallMwSeries"]]


def _prices(result: dict[str, Any]) -> list[float]:
    return [row["value"] for row in result["reserve"]["priceSeries"]]


def _costs(result: dict[str, Any]) -> dict[str, float]:
    return {c["label"]: c["value"] for c in result["costBreakdown"]}


def test_missing_reserve_is_reported_and_priced_at_the_shortfall_price() -> None:
    """200 MW of capacity serve 90 MW, so 110 MW can stand by of the 130 asked: 20 MW short in both steps of 3 h.

    Shortfall 20 x 6 h = 120 MWh, penalty 120 x 500 = 60,000. The energy is still cheap alone: 90 x 6 h x 10 = 5,400."""
    model = _two_gen_model(load_mw=90.0)
    model["snapshots"] = [{**s, "objective": 3.0, "generators": 3.0, "stores": 3.0} for s in model["snapshots"]]
    result = run_pypsa(model, SCENARIO, _fixed(requirementMw=130, shortfallPrice=500))
    reserve = result["reserve"]
    assert _short(result) == pytest.approx([20.0, 20.0], abs=1e-6)
    assert _prices(result) == pytest.approx([500.0, 500.0], rel=1e-6)
    assert (reserve["shortfallMwh"], reserve["shortfallHours"], reserve["shortfallCost"]) == pytest.approx((120.0, 6.0, 60_000.0), rel=1e-6)
    assert reserve["shortfallPrice"] == 500
    assert _costs(result)["Reserve shortfall"] == pytest.approx(60_000)
    assert _costs(result)["Fuel cost"] == pytest.approx(5_400)
    assert any(s["label"] == "Reserve shortfall" and s["value"] == "120.0 MWh" for s in reserve["summary"])


@pytest.mark.parametrize("price, short, cheap, reserve_price", [(None, None, 70.0, 70.0), (500, 0.0, 70.0, 70.0), (50, 20.0, 90.0, 50.0)])
def test_reserve_is_given_up_only_when_holding_it_costs_more(price: float | None, short: float | None, cheap: float, reserve_price: float) -> None:
    """Only cheap holds the 30 MW. It has 10 MW free; the other 20 cost 80 - 10 = 70 per MW, as the peaker replaces it.

    Above 70 the price changes nothing against the hard rule; at 50 the 20 MW are left missing."""
    result = run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, _fixed(requirementMw=30, providerSelector="carrier=gas", shortfallPrice=price))
    assert _dispatch(result, "cheap") == pytest.approx([cheap] * 2, abs=1e-6)
    assert _prices(result) == pytest.approx([reserve_price] * 2, rel=1e-6)
    assert _short(result) == ([] if short is None else pytest.approx([short] * 2, abs=1e-6))
    assert ("Reserve shortfall" in _costs(result)) == bool(short)


def test_the_shortfall_of_every_rolling_window_is_kept() -> None:
    """Load 90 MW, but 150 MW in hours 2 and 7: 50 MW are free there of the 60 asked, so 10 MW are missing. Windows of 4 h, 2 h accepted."""
    model = _two_gen_model(load_mw=90.0, n_snaps=8)
    for i in (2, 7):
        model["loads-p_set"][i]["load"] = 150.0
    result = run_pypsa(model, SCENARIO, {**_fixed(requirementMw=60, shortfallPrice=300), "rollingConfig": {"enabled": True, "horizonHours": 4, "overlapHours": 2}})
    expected = [0.0] * 8
    expected[2] = expected[7] = 10.0
    assert _short(result) == pytest.approx(expected, abs=1e-6)
    assert [_prices(result)[i] for i in (2, 7)] == pytest.approx([300.0, 300.0], rel=1e-6)
    assert result["reserve"]["shortfallCost"] == pytest.approx(2 * 10 * 300)


def test_a_run_with_unit_commitment_reports_the_shortfall() -> None:
    """No dual exists there, so there is no price; the 20 MW of the first case are still reported."""
    model = _two_gen_model(load_mw=90.0)
    model["generators"][0].update(committable=True, p_min_pu=0.5)
    result = run_pypsa(model, SCENARIO, _fixed(requirementMw=130, shortfallPrice=500))
    assert _short(result) == pytest.approx([20.0, 20.0], abs=1e-6) and _prices(result) == []
    assert result["reserve"]["shortfallCost"] == pytest.approx(20_000)


HINT = "operating reserve may be the cause"


def test_without_a_price_the_error_says_the_reserve_may_be_the_cause() -> None:
    options = {"enableLoadShedding": True}
    with pytest.raises(HTTPException) as err:
        run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, {**_fixed(requirementMw=230), **options})
    assert HINT in err.value.detail and "shortfall price" in err.value.detail and "infeasible" in err.value.detail
    # With a price, load shedding does not help either: diesel-free, 110 MW stand by and 120 are missing.
    assert _short(run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, {**_fixed(requirementMw=230, shortfallPrice=1), **options})) == pytest.approx([120.0] * 2, abs=1e-6)
    # Without a reserve nothing points to it.
    with pytest.raises(HTTPException) as err:
        run_pypsa(_two_gen_model(load_mw=300.0), SCENARIO, {"enableLoadShedding": False})
    assert HINT not in err.value.detail


@pytest.mark.parametrize("failing", [0, 5])
def test_a_rolling_window_without_a_solution_names_the_reserve_too(failing: int) -> None:
    model = _two_gen_model(load_mw=90.0, n_snaps=6)
    model["loads-p_set"][failing]["load"] = 190.0
    options = {**_fixed(requirementMw=60), "rollingConfig": {"enabled": True, "horizonHours": 2, "overlapHours": 0}}
    if failing:
        notes = " ".join(run_pypsa(model, SCENARIO, options)["narrative"])
        assert "stopped at window 3" in notes and notes.count(HINT) == 1
        return
    with pytest.raises(HTTPException) as err:
        run_pypsa(model, SCENARIO, options)
    assert err.value.detail.count(HINT) == 1


def test_a_run_without_an_active_provider_is_short_of_all_its_reserve() -> None:
    model = _two_gen_model(load_mw=90.0)
    model["generators"][1]["active"] = False
    config = {"requirementMw": 30, "providerSelector": "carrier=coal"}
    result = run_pypsa(model, SCENARIO, _fixed(**config, shortfallPrice=40))
    assert _short(result) == pytest.approx([30.0] * 2) and _prices(result) == pytest.approx([40.0] * 2)
    with pytest.raises(HTTPException, match="can hold it"):
        run_pypsa(model, SCENARIO, _fixed(**config))
    with pytest.raises(HTTPException, match="can hold it"):  # names nothing at all: a mistake, with any price
        run_pypsa(model, SCENARIO, _fixed(requirementMw=30, providerSelector="carrier=oil", shortfallPrice=40))


def test_storage_can_hold_the_reserve_alone() -> None:
    """Wind may not hold reserve (thermal only), so the store does: 50 MW, its rating, of the 70 asked."""
    model = _with_storage(100.0)
    for g in model["generators"]:
        g["carrier"] = "wind"
    model["carriers"].append({"name": "wind"})
    result = run_pypsa(model, SCENARIO, _fixed(requirementMw=70, providers="thermal", includeStorageUnits=True, reserveDurationHours=1, shortfallPrice=40))
    assert _short(result) == pytest.approx([20.0] * 2, abs=1e-6)


@pytest.mark.parametrize("price", [0, -5, "much", float("inf")])
def test_a_bad_shortfall_price_is_refused(price: Any) -> None:
    with pytest.raises(HTTPException, match="shortfallPrice"):
        run_pypsa(_two_gen_model(), SCENARIO, _fixed(shortfallPrice=price))


def test_the_holding_cost_is_in_the_cost_breakdown() -> None:
    """30 MW x 3 per MW and hour x 2 h = 180."""
    result = run_pypsa(_two_gen_model(load_mw=90.0), SCENARIO, _fixed(requirementMw=30, reserveCost=3))
    assert _costs(result)["Reserve holding cost"] == pytest.approx(180)


# ── 11. largestUnit follows the capacity that the solve chooses: L >= P_g ─────


def _expansion(**flex: Any) -> dict[str, list[dict[str, Any]]]:
    """Fixed 100 and 100 MW, load 60 MW, and ``flex`` at 1 per MWh with nothing built."""
    model = _two_gen_model(load_mw=60.0)
    model["generators"].append({"name": "flex", "bus": "b0", "carrier": "gas", "p_nom": 0.0, "p_nom_extendable": True, "marginal_cost": 1.0, "capital_cost": 0.0, **flex})
    return model


def _need(result: dict[str, Any]) -> list[float]:
    return [row["value"] for row in result["reserve"]["requirementMwSeries"]]


def _built(result: dict[str, Any], name: str) -> float:
    return float(result["outputs"]["static"]["generators"][name]["p_nom_opt"])


def test_the_requirement_grows_with_the_unit_that_is_built() -> None:
    """flex must be at least 150 MW, so the reserve is 150, not the 100 of the largest existing unit."""
    result = run_pypsa(_expansion(p_nom_min=150.0, capital_cost=5.0), SCENARIO, {"reserveConfig": {"enabled": True, "requirementType": "largestUnit"}})
    assert _built(result, "flex") == pytest.approx(150.0)
    assert _need(result) == pytest.approx([150.0] * 2)
    assert min(row["value"] for row in result["reserve"]["providedMwSeries"]) >= 150.0 - 1e-6
    # A unit below the existing ones does not set it.
    result = run_pypsa(_expansion(p_nom_min=40.0, capital_cost=5000.0), SCENARIO, {"reserveConfig": {"enabled": True, "requirementType": "largestUnit"}})
    assert _need(result) == pytest.approx([100.0] * 2)


def test_building_a_unit_raises_the_requirement_with_it() -> None:
    """Load 190 MW, 200 MW exist. With P MW of flex the reserve that can be held is 10 + P, and max(100, P) is asked: P >= 90.

    flex is the cheapest energy, so it is built for all of the load, P = 190, and the requirement follows from 100 to 190 MW."""
    model = _expansion(capital_cost=0.001)
    model["loads-p_set"] = [{**row, "load": 190.0} for row in model["loads-p_set"]]
    result = run_pypsa(model, SCENARIO, {"reserveConfig": {"enabled": True, "requirementType": "largestUnit"}})
    assert _built(result, "flex") == pytest.approx(190.0, abs=1e-4)
    assert _need(result) == pytest.approx([190.0] * 2, abs=1e-4)


def test_the_stored_result_gives_the_same_requirement_and_reserve() -> None:
    from backend.run.engine.results.derive_outputs import derive_results_from_outputs

    model = _expansion(p_nom_min=150.0, capital_cost=5.0)
    options = {"reserveConfig": {"enabled": True, "requirementType": "largestUnit", "shortfallPrice": 100}}
    result = run_pypsa(model, SCENARIO, options)
    held = result["outputs"]["series"]["generators-r"]
    assert [sum(v for k, v in row.items() if k != "snapshot") for row in held] == pytest.approx([r["value"] for r in result["reserve"]["providedMwSeries"]])
    again = derive_results_from_outputs(model, result["outputs"], SCENARIO, options)
    assert _need(again) == pytest.approx(_need(result)) and _short(again) == pytest.approx(_short(result), abs=1e-6)
    assert again["reserve"]["byGenerator"] and again["outputs"]["series"]["generators-r"] == held


def test_a_committable_unit_that_is_sized_here_holds_reserve_while_it_runs() -> None:
    """Spinning. The fixed units may not hold reserve; flex (p_min_pu 0.5) runs at p and holds 30, so P >= p + 30 and p >= P / 2.

    Its energy is the cheapest, 60 MW, so P = 90. Before, its headroom was the 0 MW that stood before the solve."""
    model = _expansion(capital_cost=1.0, committable=True, p_min_pu=0.5, p_nom_max=500.0, carrier="new")
    model["carriers"].append({"name": "new"})
    result = run_pypsa(model, SCENARIO, _fixed(providerSelector="carrier=new", spinning=True, minStableLoad=0.5))
    assert _built(result, "flex") == pytest.approx(90.0, abs=1e-4)
    assert _reserve(result)["flex"] == pytest.approx(30.0, abs=1e-4)
    assert _dispatch(result, "flex") == pytest.approx([60.0] * 2, abs=1e-4)


def test_the_asset_chart_offers_the_reserve_held() -> None:
    from backend.results.results.analytics.assets import details, metric_options

    model = _with_storage(100.0)
    result = run_pypsa(model, SCENARIO, _fixed(requirementMw=150, includeStorageUnits=True, reserveDurationHours=1))
    seen = details.derive_asset_details(model, result["outputs"], "$")
    for focus, name in (("generator", "peaker"), ("storageUnit", "phs1")):
        for keys in ([name], []):
            (option,) = [o for o in metric_options.build_metric_options(seen, model, focus, keys, "asset", "$") if o["key"] == "reserve"]
            assert option["unit"] == "MW" and len(option["rows"]) == 2
    plain = details.derive_asset_details(model, run_pypsa(model, SCENARIO, {})["outputs"], "$")
    assert "reserve" not in {o["key"] for o in metric_options.build_metric_options(plain, model, "generator", [], "carrier", "$")}


# ── as entered: how often the largest unit counts, and the error of any carrier ──


def test_the_largest_unit_counts_as_often_as_stated_also_with_a_size_the_run_chooses() -> None:
    """Load 50 MW, units of 100 MW: 1.5 x 100 = 150 MW of reserve."""
    n = _network_of([("a", "gas", 100.0), ("b", "coal", 100.0)])
    cfg = {"enabled": True, "requirementType": "largestUnit", "largestUnitCount": 1.5}
    assert list(reserves.requirement_of_network(n, cfg, n.snapshots)) == [150.0, 150.0]
    model = _two_gen_model(load_mw=50.0)
    model["generators"][1] |= {"p_nom_extendable": True, "capital_cost": 1.0}
    # a (100 MW, fixed) and b (x MW): with x <= 100 they must hold 1.5 x 100 and serve 50, so 100 + x = 200.
    res = run_pypsa(model, SCENARIO, {"reserveConfig": cfg})
    assert res["reserve"]["requirementMwSeries"][0]["value"] == pytest.approx(150.0, abs=1e-4)
    assert any("1.5 x largest unit" in str(x) for x in res["narrative"])


def _network_of(units: list[tuple[str, str, float]]) -> Any:
    import pypsa

    n = pypsa.Network()
    n.set_snapshots(range(2))
    n.add("Bus", "b")
    n.add("Load", "l", bus="b", p_set=50.0)
    for name, carrier, mw in units:
        n.add("Generator", name, bus="b", carrier=carrier, p_nom=mw)
    return n


def test_a_carrier_has_the_forecast_error_that_is_stated_for_it() -> None:
    """0.1 x 40 (tidal, stated) + 0.3 x 20 (wind, stated: not the 0.5 for wind) + 0.2 x 10 (solar, by its name) = 12 MW."""
    n = _network_of([("t", "tidal", 40.0), ("w", "wind", 20.0), ("s", "solar", 10.0), ("g", "gas", 100.0)])
    cfg = {"enabled": True, "requirementType": "fixed", "windError": 0.5, "solarError": 0.2, "carrierErrors": {"tidal": 0.1, "wind": 0.3}}
    reserves.validate_reserve_config(cfg)
    assert list(reserves.requirement_of_network(n, cfg, n.snapshots)) == pytest.approx([12.0, 12.0])


def test_the_reserve_price_has_the_currency_of_the_project() -> None:
    res = run_pypsa(_two_gen_model(), SCENARIO, {"currencySymbol": "KRW", "reserveConfig": {"enabled": True, "requirementType": "fixed", "requirementMw": 50}})
    price = next(row["value"] for row in res["reserve"]["summary"] if row["label"] == "Mean reserve price")
    assert price.endswith("/MW") and "$" not in price and price.startswith("KRW")
