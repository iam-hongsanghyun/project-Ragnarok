"""Validation and the model check name every row that points at a bus or a carrier the model does not have."""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.core.session.payloads import RunPayload
from backend.app.model.model_check.checks import check_model
from backend.pypsa.network import build_network
from backend.pypsa.network.validators import validate_model


def model(**extra: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    base: dict[str, list[dict[str, Any]]] = {
        "snapshots": [{"snapshot": "2030-01-01T00:00:00"}],
        "carriers": [{"name": "gas"}],
        "buses": [{"name": "A"}, {"name": "B"}],
        "generators": [{"name": "g", "bus": "A", "carrier": "gas", "p_nom": 100}],
        "loads": [{"name": "l", "bus": "A", "p_set": 50}],
    }
    return {name: base.get(name, []) + extra.get(name, []) for name in {**base, **extra}}


MANY = model(
    generators=[{"name": f"g{i}", "bus": "X", "p_nom": 1} for i in range(7)],
    loads=[{"name": "l2", "bus": "Y", "p_set": 5}],
    links=[{"name": "k1", "bus0": "A", "bus1": "X", "p_nom": 5}, {"name": "k2", "bus0": "A", "bus1": "B", "bus2": "Z", "p_nom": 5}],
    storage_units=[{"name": "s", "bus": "X", "carrier": "battery", "p_nom": 5}],
    stores=[{"name": "t", "bus": "B", "carrier": "battery"}, {"name": "u", "bus": "B", "carrier": "tank"}],
)
BUS_ROWS = {*(f"'g{i}'" for i in range(7)), "'l2'", "'k1'", "'k2'", "'s'"}


def test_validate_names_every_row_with_a_missing_bus() -> None:
    out = validate_model(RunPayload(model=MANY))
    found = [e for e in out["errors"] if "not on the buses sheet" in e]
    assert not out["valid"]
    assert all(any(row in e for e in found) for row in BUS_ROWS)
    assert any("bus2" in e and "'Z'" in e and "'k2'" in e for e in found)
    with pytest.raises(HTTPException):  # the run refuses the same model
        build_network(MANY, {}, {})


def test_validate_names_every_row_with_a_missing_carrier_and_the_run_still_goes() -> None:
    lacking = {k: v for k, v in MANY.items() if k != "links"}
    lacking["generators"], lacking["loads"] = lacking["generators"][:1], lacking["loads"][:1]
    lacking["storage_units"] = [{**lacking["storage_units"][0], "bus": "A"}]
    out = validate_model(RunPayload(model=lacking))
    found = [w for w in out["warnings"] if "not on the carriers sheet" in w]
    assert out["valid"], out["errors"]
    assert all(any(row in w for w in found) for row in ("'s'", "'t'", "'u'"))
    build_network(lacking, {}, {})


def test_the_model_check_names_them_too() -> None:
    found = check_model(MANY)["findings"]
    buses = " ".join(f["message"] for f in found if f["code"] == "missing_bus")
    carriers = " ".join(f["message"] for f in found if f["code"] == "missing_carrier")
    assert all(row in buses for row in BUS_ROWS)
    assert all(row in carriers for row in ("'s'", "'t'", "'u'"))


def test_numbers_as_names_and_blank_ports_are_no_fault() -> None:
    sound = {**model(), "buses": [{"name": 1}, {"name": "2"}], "generators": [{"name": "g", "bus": 1.0, "carrier": "gas", "p_nom": 9}],
             "loads": [{"name": "l", "bus": "1", "p_set": 5}], "links": [{"name": "k", "bus0": 1, "bus1": 2, "bus2": "", "bus3": None}]}
    assert not [e for e in validate_model(RunPayload(model=sound))["errors"] if "buses sheet" in e]
    assert not [f for f in check_model(sound)["findings"] if f["code"].startswith("missing_")]
