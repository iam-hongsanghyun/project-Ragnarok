"""What may be stated for the operating configurations of a plant, and how it is kept: the checks, the derived numbers, edits and the API. Nothing is solved."""
from __future__ import annotations

from typing import Any

import pytest

from backend.app.model.plants import catalog
from backend.app.model.plants.registry import registry_map

from backend.tests._plants_fixtures import add_plant, grid

GT = {"name": "1 GT", "minMw": 20, "maxMw": 60, "efficiency": 0.36}
CC = {"name": "1 GT + ST", "minMw": 80, "maxMw": 200, "heatRateGjPerMwh": 6.5, "minLoadHeatRateGjPerMwh": 7.2}
MOVES = [{"from": "off", "to": "1 GT"}, {"from": "1 GT", "to": "off"}, {"from": "1 GT", "to": "1 GT + ST", "cost": 100}, {"from": "1 GT + ST", "to": "1 GT"}]


def spec(**more: Any) -> dict[str, Any]:
    return {"committable": True, "configurations": [GT, CC], "transitions": MOVES, **more}


def test_derived_numbers() -> None:
    found = catalog.build_plant("ccgt", spec(), grid(4))["registry"]["configurations"]
    gt, cc = found["modes"]
    assert found["capacityMw"] == 200 and not found["plain"]
    assert (gt["noLoadFuelMw"], gt["incrementalHeatRate"]) == pytest.approx((0.0, 1 / 0.36))
    slope = (200 * 6.5 - 80 * 7.2) / 3.6 / 120
    assert (cc["incrementalHeatRate"], cc["noLoadFuelMw"], cc["efficiency"]) == pytest.approx((slope, 200 * 6.5 / 3.6 - 200 * slope, 3.6 / 6.5))


@pytest.mark.parametrize("change, why", [
    ({"configurations": [GT, GT]}, "1 GT"),
    ({"configurations": [{**GT, "name": "off"}, CC]}, "off"),
    ({"configurations": [{**GT, "minMw": 70}, CC]}, "minimum|minMw"),
    ({"configurations": [{**GT, "efficiency": None}, CC]}, "efficiency"),
    ({"configurations": [{**GT, "heatRateGjPerMwh": 10}, CC]}, "heat rate|heatRate"),
    ({"configurations": [{**GT, "minLoadEfficiency": 0.5}, CC]}, "efficien"),
    ({"transitions": [*MOVES, {"from": "1 GT", "to": "2 GT"}]}, "2 GT"),
    ({"transitions": [*MOVES, MOVES[0]]}, "twice|more than once|once"),
    ({"transitions": [*MOVES, {"from": "1 GT", "to": "1 GT"}]}, "another configuration"),
    ({"startConfiguration": "3 GT"}, "3 GT"),
    ({"extendable": True}, "size|capacity"),
])
def test_what_cannot_work_is_refused_with_the_reason(change: dict[str, Any], why: str) -> None:
    with pytest.raises(catalog.PlantError, match=why):
        catalog.build_plant("ccgt", spec(**change), grid(4))


def test_a_size_that_the_configurations_replace_is_said() -> None:
    assert any("300 MW is not used" in w for w in catalog.build_plant("ccgt", spec(pNom=300), grid(4))["warnings"])
    assert not any("is not used" in w for w in catalog.build_plant("ccgt", spec(pNom=200), grid(4))["warnings"])


def test_configurations_switch_unit_commitment_on() -> None:
    model, built = add_plant(grid(4), "ccgt", spec(committable=False))
    assert model["links"][0]["committable"] is True and any("unit commitment" in w for w in built["warnings"])


def test_an_edit_keeps_what_it_does_not_name_and_clearing_gives_the_plain_plant_back() -> None:
    model, _ = add_plant(grid(4), "ccgt", spec(startConfiguration="1 GT"))
    built = catalog.edit_plant(model, "ccgt", {"configurations": {"1 GT": {"name": "open cycle"}, "1 GT + ST": {"maxMw": 210}}})
    assert built["registry"]["spec"]["pNom"] == 210 and not any("is not used" in w for w in built["warnings"])
    kept = built["registry"]["spec"]
    assert [t["from"] for t in kept["transitions"]] == ["off", "open cycle", "open cycle", "1 GT + ST"] and kept["startConfiguration"] == "open cycle"
    cleared = catalog.edit_plant(model, "ccgt", {"configurations": [], "pNom": 200})
    assert "configurations" not in cleared["registry"] and "transitions" not in cleared["registry"]["spec"]


def test_the_configurations_are_read_back_from_the_stored_model() -> None:
    model, built = add_plant(grid(4), "ccgt", spec())
    assert registry_map(model)["ccgt"]["configurations"] == built["registry"]["configurations"]


def test_the_field_list_says_what_the_screen_needs() -> None:
    fields = {f["key"]: f for f in next(t for t in catalog.list_types() if t["id"] == "ccgt")["fields"]}
    assert fields["configurations"]["default"] == [] and fields["transitions"]["of"] == "configurations" and fields["transitions"]["noun"] == "Transition"
    assert [c["key"] for c in fields["transitions"]["columns"]][:2] == ["from", "to"] and fields["transitions"]["columns"][0]["also"] == ["off"]
    assert "configurations" not in {f["key"] for f in next(t for t in catalog.list_types() if t["id"] == "ocgt")["fields"]}
