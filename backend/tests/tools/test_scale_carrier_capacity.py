"""Unit tests for the scale-carrier-capacity transform (pure function)."""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.tools.forge.carrier_capacity import scale_carrier_capacity


def _model() -> dict[str, list[dict[str, Any]]]:
    return {
        "generators": [
            {"name": "W1", "carrier": "wind", "p_nom": 30.0},
            {"name": "W2", "carrier": "wind", "p_nom": 10.0},
            {"name": "G1", "carrier": "gas", "p_nom": 100.0},
        ],
    }


def _by_name(model: dict[str, list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    return {g["name"]: g for g in model["generators"]}


def test_proportional_cap_preserves_ratio_and_hits_target():
    m = _model()
    r = scale_carrier_capacity(m, carrier="wind", target_mw=100.0, component="generators", method="proportional", mode="cap")
    g = _by_name(r["model"])
    assert r["before"] == pytest.approx(40.0)
    assert r["after"] == pytest.approx(100.0)
    # 30:10 → 75:25, written to p_nom_max, marked extendable.
    assert g["W1"]["p_nom_max"] == pytest.approx(75.0)
    assert g["W2"]["p_nom_max"] == pytest.approx(25.0)
    assert g["W1"]["p_nom_extendable"] is True and g["W2"]["p_nom_extendable"] is True
    # Other carriers are untouched.
    assert g["G1"]["p_nom"] == 100.0 and "p_nom_max" not in g["G1"]


def test_fix_mode_sets_p_nom_exactly():
    m = _model()
    r = scale_carrier_capacity(m, carrier="wind", target_mw=50.0, component="generators", method="proportional", mode="fix")
    g = _by_name(r["model"])
    assert g["W1"]["p_nom"] == pytest.approx(37.5)
    assert g["W2"]["p_nom"] == pytest.approx(12.5)
    assert g["W1"]["p_nom_extendable"] is False
    assert g["W1"]["p_nom"] + g["W2"]["p_nom"] == pytest.approx(50.0)


def test_equal_method_splits_evenly():
    m = _model()
    r = scale_carrier_capacity(m, carrier="wind", target_mw=80.0, component="generators", method="equal", mode="fix")
    g = _by_name(r["model"])
    assert g["W1"]["p_nom"] == pytest.approx(40.0)
    assert g["W2"]["p_nom"] == pytest.approx(40.0)


def test_no_capacity_has_no_shares_to_scale():
    m = {"generators": [{"name": "W1", "carrier": "wind", "p_nom": 0.0}, {"name": "W2", "carrier": "wind"}]}
    with pytest.raises(HTTPException, match="Choose equal or custom"):
        scale_carrier_capacity(m, carrier="wind", target_mw=100.0, component="generators", method="proportional", mode="fix")


def test_the_route_names_what_is_not_given():
    answer = TestClient(app).post("/api/transform/scale-carrier-capacity", json={"sessionId": "none", "carrier": "wind", "targetMw": 1, "mode": "cap"})
    assert answer.status_code == 400 and "not given: component, method." in answer.json()["detail"]


def test_custom_shares_assigned():
    m = _model()
    r = scale_carrier_capacity(
        m, carrier="wind", target_mw=100.0, method="custom", component="generators",
        mode="fix", shares={"W1": 60.0, "W2": 40.0},
    )
    g = _by_name(r["model"])
    assert g["W1"]["p_nom"] == pytest.approx(60.0)
    assert g["W2"]["p_nom"] == pytest.approx(40.0)


def test_custom_shares_must_sum_to_target():
    with pytest.raises(HTTPException):
        scale_carrier_capacity(
            _model(), carrier="wind", target_mw=100.0, method="custom", component="generators",
            mode="fix", shares={"W1": 60.0, "W2": 30.0},  # sums to 90, not 100
        )


def test_custom_shares_reject_unknown_generator():
    with pytest.raises(HTTPException):
        scale_carrier_capacity(
            _model(), carrier="wind", target_mw=100.0, method="custom", component="generators",
            mode="fix", shares={"W1": 100.0, "NOPE": 0.0},
        )


def test_unknown_carrier_raises():
    with pytest.raises(HTTPException):
        scale_carrier_capacity(_model(), carrier="coal", target_mw=50.0, component="generators", method="equal", mode="cap")


def test_bad_method_and_mode_raise():
    with pytest.raises(HTTPException):
        scale_carrier_capacity(_model(), carrier="wind", target_mw=10.0, component="generators", method="nope", mode="cap")
    with pytest.raises(HTTPException):
        scale_carrier_capacity(_model(), carrier="wind", target_mw=10.0, component="generators", method="equal", mode="nope")


def test_another_component_and_what_is_said():
    """Links of 60 and 40 MW to 50 MW: 30 and 20 by hand; both are lowered, and L2 must be at least 25."""
    model = {"links": [{"name": "L1", "carrier": "dc", "p_nom": 60.0}, {"name": "L2", "carrier": "dc", "p_nom": 40.0, "p_nom_min": 25.0}],
             "lines": [{"name": "A", "carrier": "AC", "s_nom": 10.0}], "generators": [{"name": "G", "carrier": "dc", "p_nom": 1.0}]}
    out = scale_carrier_capacity(model, carrier="dc", target_mw=50.0, method="proportional", mode="cap", component="links")
    assert [r["p_nom_max"] for r in out["model"]["links"]] == [30.0, 20.0]
    assert "lowered to it: L1, L2" in out["notes"][0] and out["notes"][1].endswith("L2.")
    assert model["generators"][0]["p_nom"] == 1.0
    out = scale_carrier_capacity(model, carrier="AC", target_mw=25.0, method="proportional", mode="fix", component="lines")
    assert out["model"]["lines"][0]["s_nom"] == 25.0 and out["model"]["lines"][0]["s_nom_extendable"] is False
    with pytest.raises(HTTPException, match="no capacity"):
        scale_carrier_capacity(model, carrier="AC", target_mw=1.0, method="equal", mode="cap", component="buses")
