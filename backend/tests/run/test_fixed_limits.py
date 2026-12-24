"""``options.fixedLimitsAsBounds``: the limits of fixed capacity as variable bounds instead of constraint rows.

The problem is the same, so on a model with one optimal point every reported number must be the same, the duals of the
removed rows (``mu_lower`` / ``mu_upper``) included. Costs, demand and profiles are pinned random draws, which rules
out ties.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.run.engine.results import run_pypsa

T = 48


def _model() -> dict[str, Any]:
    rng = np.random.default_rng(3)
    stamps = [s.isoformat() for s in pd.date_range("2030-01-01", periods=T, freq="h")]
    load = {b: np.round(rng.uniform(60, 140, T), 3) for b in ("L1", "L2", "L3")}
    wind = np.round(rng.uniform(0, 1, T), 3)
    wind[5:9] = 0.0  # upper limit = lower limit = 0
    return {
        "snapshots": [{"snapshot": s, "objective": 2, "generators": 2, "stores": 2} for s in stamps],
        "carriers": [{"name": c} for c in ("wind", "coal", "gas", "battery", "AC")],
        "buses": [{"name": b, "v_nom": 345, "carrier": "AC"} for b in ("b1", "b2", "b3")],
        "loads": [{"name": f"L{i}", "bus": f"b{i}"} for i in (1, 2, 3)],
        "loads-p_set": [{"snapshot": s, **{k: float(v[i]) for k, v in load.items()}} for i, s in enumerate(stamps)],
        "generators": [
            {"name": "wind", "bus": "b1", "carrier": "wind", "p_nom": 150, "marginal_cost": 0.37},
            {"name": "coal", "bus": "b1", "carrier": "coal", "p_nom": 180, "p_min_pu": 0.3, "marginal_cost": 71.13, "ramp_limit_up": 0.2},
            {"name": "gas", "bus": "b2", "carrier": "gas", "p_nom": 250, "marginal_cost": 57.71},
            {"name": "peaker", "bus": "b3", "carrier": "gas", "p_nom": 300, "marginal_cost": 93.3},
            {"name": "new", "bus": "b3", "carrier": "gas", "p_nom_extendable": True, "p_nom_max": 40, "capital_cost": 900.0, "marginal_cost": 49.9},
        ],
        "generators-p_max_pu": [{"snapshot": s, "wind": float(wind[i])} for i, s in enumerate(stamps)],
        "lines": [{"name": f"l{a}{b}", "bus0": f"b{a}", "bus1": f"b{b}", "x": 0.1 * (a + b), "r": 0.01, "s_nom": 70} for a, b in ((1, 2), (2, 3), (1, 3))],
        "links": [{"name": "dc", "bus0": "b1", "bus1": "b3", "p_nom": 30, "p_min_pu": -1, "efficiency": 0.97, "marginal_cost": 0.11}],
        "storage_units": [{"name": "bat", "bus": "b2", "carrier": "battery", "p_nom": 25, "max_hours": 4, "marginal_cost": 0.23,
                           "efficiency_store": 0.93, "efficiency_dispatch": 0.95, "cyclic_state_of_charge": True}],
        "RAGNAROK_Schema": [{"ragnarok_schema_version": 4}],
    }


def _run(model: dict[str, Any], **options: Any) -> dict[str, Any]:
    return run_pypsa(model, {"carbonPrice": 0.0, "discountRate": 0.0}, {"enableLoadShedding": False, **options})


def _moved(res: dict[str, Any]) -> bool:
    return any("handed to the solver as variable bounds" in n for n in res["narrative"])


def _assert_same(a: dict[str, Any], b: dict[str, Any]) -> None:
    sa, sb = a["outputs"]["series"], b["outputs"]["series"]
    assert set(sa) == set(sb)
    for sheet, rows in sa.items():
        x, y = pd.DataFrame(rows).set_index("snapshot"), pd.DataFrame(sb[sheet]).set_index("snapshot")
        assert list(x.columns) == list(y.columns), sheet
        np.testing.assert_allclose(y.to_numpy(float), x.to_numpy(float), rtol=1e-7, atol=1e-6, err_msg=sheet)


def test_every_output_series_is_the_same_with_the_limits_as_bounds() -> None:
    rows, bounds = _run(_model()), _run(_model(), fixedLimitsAsBounds=True)
    assert not _moved(rows) and _moved(bounds)
    for sheet in ("generators", "links", "lines", "storage_units"):
        for side in ("mu_upper", "mu_lower"):
            assert f"{sheet}-{side}" in rows["outputs"]["series"]
    # the case is not empty: limits bind on both sides
    mu = rows["outputs"]["series"]
    assert pd.DataFrame(mu["generators-mu_upper"])["wind"].min() < -1 and pd.DataFrame(mu["generators-mu_lower"])["coal"].max() > 1
    _assert_same(rows, bounds)
    for a, b in zip(rows["expansionResults"], bounds["expansionResults"], strict=True):
        np.testing.assert_allclose(b["p_nom_opt_mw"], a["p_nom_opt_mw"], rtol=1e-7, atol=1e-6)


def test_line_losses_keep_their_rows() -> None:
    """With losses a line limit holds two variables, so lines keep their rows and the other limits still move."""
    a = _run(_model(), transmissionLosses=True)
    b = _run(_model(), transmissionLosses=True, fixedLimitsAsBounds=True)
    assert _moved(b)
    _assert_same(a, b)


@pytest.mark.parametrize("options", [{}, {"rollingConfig": {"enabled": True, "horizonSnapshots": 24, "overlapSnapshots": 0}}])
def test_the_option_is_off_by_default_and_ignored_by_rolling_runs(options: dict[str, Any]) -> None:
    m = _model()
    m["generators"] = [g for g in m["generators"] if not g.get("p_nom_extendable")]
    m["storage_units"][0]["cyclic_state_of_charge"] = False
    assert not _moved(_run(m, **options, **({"fixedLimitsAsBounds": True} if options else {})))


def test_contradicting_limits_are_still_reported_as_infeasible() -> None:
    m = _model()
    m["generators"][2].update({"p_min_pu": 0.9, "p_max_pu": 0.2})
    messages = []
    for flag in (False, True):
        with pytest.raises(Exception) as ei:
            _run(m, fixedLimitsAsBounds=flag)
        messages.append(str(getattr(ei.value, "detail", ei.value)))
    assert messages[0] == messages[1]
