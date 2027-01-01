"""Asset-swap / repowering what-if (DW2) — before vs after delta.

Retire a gas fleet and replace it 1:1 with solar (which has an availability
profile in the model). Emissions must fall; the delta block must be internally
consistent (after − before).
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from backend.run.engine.results import run_pypsa

SCENARIO = {"discountRate": 0.05, "carbonPrice": 50.0}


def _model() -> dict[str, list[dict[str, Any]]]:
    snaps = [f"2030-01-01T0{h}:00:00" for h in range(6)]
    load = [80, 120, 160, 100, 140, 90]
    solar_pu = [0.0, 0.6, 0.9, 0.7, 0.4, 0.0]
    return {
        "buses": [{"name": "b"}],
        "carriers": [{"name": "gas", "co2_emissions": 0.4}, {"name": "solar"}, {"name": "backup"}],
        "snapshots": [{"snapshot": s} for s in snaps],
        "loads": [{"name": "L", "bus": "b", "p_set": 100}],
        "loads-p_set": [{"snapshot": s, "L": v} for s, v in zip(snaps, load)],
        "generators": [
            {"name": "gas1", "bus": "b", "carrier": "gas", "p_nom": 200, "marginal_cost": 60},
            # A small existing solar unit provides the cost + availability profile
            # the replacement inherits; a big battery-free backstop keeps feasibility.
            {"name": "solar0", "bus": "b", "carrier": "solar", "p_nom": 10, "marginal_cost": 0, "capital_cost": 90000},
            {"name": "backstop", "bus": "b", "carrier": "backup", "p_nom": 0, "p_nom_extendable": True,
             "marginal_cost": 300, "capital_cost": 1},
        ],
        "generators-p_max_pu": [{"snapshot": s, "solar0": v} for s, v in zip(snaps, solar_pu)],
    }


def test_asset_swap_gas_to_solar_cuts_emissions() -> None:
    # Retire gas → solar via a carrier filter. A separate 'backup' carrier keeps
    # the after-system feasible in solar's zero-output hours.
    res = run_pypsa(
        _model(), SCENARIO,
        {"assetSwapConfig": {"enabled": True, "removeFilters": [{"field": "carrier", "values": ["gas"]}], "addCarrier": "solar"}},
    )
    sw = res["assetSwap"]
    assert sw is not None
    assert "carrier" in sw["removeSummary"] and sw["addCarrier"] == "solar"
    assert sw["removedCount"] == 1 and sw["addedCapacityMW"] > 0
    assert sw["replacementFirm"] is False  # inherited solar's profile
    # Emissions fall (gas retired) and the delta is consistent.
    assert sw["after"]["emissionsTonnes"] < sw["before"]["emissionsTonnes"]
    assert sw["delta"]["emissionsTonnes"] == round(
        sw["after"]["emissionsTonnes"] - sw["before"]["emissionsTonnes"], 2
    )


def test_asset_swap_multi_filter() -> None:
    # Tag gas1 with an owner and retire by carrier AND owner (multi-filter).
    model = _model()
    for g in model["generators"]:
        if g["name"] == "gas1":
            g["owner"] = "Acme"
    res = run_pypsa(
        model, SCENARIO,
        {"assetSwapConfig": {"enabled": True, "addCarrier": "solar",
                             "removeFilters": [{"field": "carrier", "values": ["gas"]}, {"field": "owner", "values": ["Acme"]}]}},
    )
    sw = res["assetSwap"]
    assert sw is not None
    assert sw["removedCount"] == 1  # only gas1 matches both carrier=gas AND owner=Acme
    assert "owner" in sw["removeSummary"]


def test_asset_swap_ratio_and_paired_storage() -> None:
    # Oversize the solar 2× and pair it with a 30 MW / 4 h battery.
    res = run_pypsa(
        _model(), SCENARIO,
        {"assetSwapConfig": {
            "enabled": True, "addCarrier": "solar",
            "removeFilters": [{"field": "carrier", "values": ["gas"]}],
            "replaceRatio": 2.0, "addStorageMW": 30, "addStorageHours": 4, "addStorageCapexPerMW": 20000,
        }},
    )
    sw = res["assetSwap"]
    assert sw is not None
    assert sw["replaceRatio"] == 2.0
    # 200 MW gas retired → 400 MW solar added (2×).
    assert sw["addedCapacityMW"] == round(sw["removedCapacityMW"] * 2.0, 2)
    assert sw["addedStorageMW"] == 30.0
    # Capex now includes the battery.
    assert sw["replacementCapex"] > 0


def test_asset_swap_fixed_replacement_is_not_extendable() -> None:
    """Default (fixed) mode: added MW is exactly retired MW × ratio, pre-solve."""
    res = run_pypsa(
        _model(), SCENARIO,
        {"assetSwapConfig": {
            "enabled": True, "addCarrier": "solar",
            "removeFilters": [{"field": "carrier", "values": ["gas"]}],
            "replaceRatio": 3.0,
        }},
    )
    sw = res["assetSwap"]
    assert sw["sizedReplacement"] is False
    # 200 MW gas × 3 = 600 MW solar, whatever the LP would have preferred.
    assert sw["addedCapacityMW"] == round(sw["removedCapacityMW"] * 3.0, 2)
    assert sw["addedCapacityMW"] == sw["replacementCapMW"]


def test_asset_swap_sized_replacement_is_solved_not_copied() -> None:
    """Sizing mode: the ratio is a ceiling and the LP picks the build.

    Solar at 90 % peak availability cannot cover the 160 MW evening peak, so the
    optimiser builds strictly less than the 3× ceiling but more than nothing —
    a number no pre-solve arithmetic produces.

    The fixture's own 90,000/MW cannot produce that, and the reason is a units
    mismatch rather than a bug. `_replacement_row` treats the inherited
    `capital_cost` as an ANNUAL cost (it writes cap_cost/AF precisely so that
    build_network's annuitisation returns it), while 1 MW of solar displaces only
    2.6 MWh of 300/MWh backup across this SIX-HOUR window — worth 780. Against
    90,000/year, building nothing is the correct answer, so the interior solution
    this test describes cannot exist at that price.

    Capex is annual and the window is not a year. Rather than scale the window and
    change what is under test, the capex is set to a figure commensurate with it.
    Marginal value per MW falls 780 → 570 → 300 → 120 as saturation bites against
    load/pu, so at 300/MW/year the build stops around 200 MW: strictly inside the
    600 MW ceiling, and a number no pre-solve arithmetic produces.
    """
    model = _model()
    for gen in model["generators"]:
        if gen["name"] == "solar0":
            gen["capital_cost"] = 300.0
    res = run_pypsa(
        model, SCENARIO,
        {"assetSwapConfig": {
            "enabled": True, "addCarrier": "solar",
            "removeFilters": [{"field": "carrier", "values": ["gas"]}],
            "replaceRatio": 3.0, "sizeReplacement": True,
        }},
    )
    sw = res["assetSwap"]
    assert sw["sizedReplacement"] is True
    assert sw["replacementCapMW"] == round(sw["removedCapacityMW"] * 3.0, 2)
    # Built capacity is a solve output, bounded by the ceiling.
    assert 0.0 < sw["addedCapacityMW"] <= sw["replacementCapMW"]
    # Capex tracks what was BUILT, not the ceiling.
    assert sw["replacementCapex"] > 0


def test_asset_swap_sized_ceiling_binds_when_solar_is_free() -> None:
    """A zero-capex replacement builds out to the ceiling — the bound holds."""
    model = _model()
    for g in model["generators"]:
        if g["name"] == "solar0":
            g["capital_cost"] = 0.0
    res = run_pypsa(
        model, SCENARIO,
        {"assetSwapConfig": {
            "enabled": True, "addCarrier": "solar",
            "removeFilters": [{"field": "carrier", "values": ["gas"]}],
            "replaceRatio": 2.0, "sizeReplacement": True,
        }},
    )
    sw = res["assetSwap"]
    assert sw["addedCapacityMW"] == sw["replacementCapMW"] == round(sw["removedCapacityMW"] * 2.0, 2)


def test_asset_swap_legacy_remove_carrier() -> None:
    # Back-compat: the old removeCarrier field still works.
    res = run_pypsa(_model(), SCENARIO, {"assetSwapConfig": {"enabled": True, "removeCarrier": "gas", "addCarrier": "solar"}})
    assert res["assetSwap"] is not None


def test_asset_swap_absent_when_disabled() -> None:
    assert run_pypsa(_model(), SCENARIO, {})["assetSwap"] is None


def test_asset_swap_that_matches_no_unit_is_refused() -> None:
    with pytest.raises(HTTPException) as stop:
        run_pypsa(_model(), SCENARIO, {"assetSwapConfig": {"enabled": True, "removeFilters": [{"field": "carrier", "values": ["nuclear"]}], "addCarrier": "solar"}})
    assert "No generator matches what the asset swap is to retire (carrier = nuclear)" in str(stop.value.detail)


def test_a_replacement_ratio_of_zero_adds_nothing_and_an_empty_one_is_one_to_one() -> None:
    base = {"enabled": True, "removeFilters": [{"field": "carrier", "values": ["gas"]}], "addCarrier": "solar"}
    added = [run_pypsa(_model(), SCENARIO, {"assetSwapConfig": {**base, "replaceRatio": r}})["assetSwap"]["addedCapacityMW"] for r in (0, None, 1)]
    assert added == [0, 200, 200]
