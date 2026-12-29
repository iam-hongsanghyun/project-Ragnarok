"""Climate Watch policy importer (I8) — emissions as data, and a CO₂ limit from a stated reduction."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest
from shapely.geometry import box

from backend.tools.data.context import ImportContext
from backend.tools.data.databases.climatewatch_policy import (
    ClimateWatchLimit,
    ClimateWatchPolicy,
    _pick_series,
)
from backend.tools.data.protocol import ConvertOptions, Region


def _region() -> Region:
    return Region("GBR", "United Kingdom", box(-8.0, 50.0, 2.0, 59.0))


class _FakeHttp:
    def __init__(self, body: Any) -> None:
        self.body = body

    async def get_json(self, url: str, *, params=None, headers=None) -> Any:
        return self.body


_BODY = {"data": [
    {"sector": "Electricity/Heat", "gas": "CO2", "unit": "MtCO₂e", "emissions": [
        {"year": 2020, "value": 120.0}, {"year": 2021, "value": 110.0}, {"year": 2022, "value": 100.0},
    ]},
    {"sector": "Electricity/Heat", "gas": "All GHG", "unit": "MtCO₂e", "emissions": [
        {"year": 2022, "value": 105.0}]},
]}


STATED = {"sector": "electricity", "base_year": 2022, "target_year": 2035, "reduction_pct": 60}


def _run(db: Any, filters: dict[str, Any]) -> Any:
    ctx = ImportContext(secrets={}, http=_FakeHttp(_BODY))
    return db.to_sheets(asyncio.run(db.fetch(_region(), filters, ctx)), ConvertOptions())


def test_pick_series_reads_the_gas_that_is_asked_for() -> None:
    assert _pick_series(_BODY["data"], "Electricity/Heat", "CO2") == {2020: 120.0, 2021: 110.0, 2022: 100.0}
    assert _pick_series(_BODY["data"], "Electricity/Heat", "N2O") == {}


def test_the_history_is_data_and_no_limit() -> None:
    frag = _run(ClimateWatchPolicy(), {})
    assert set(frag.sheets) == {"emission_history"}
    assert [(r["year"], r["gas"], r["emissions_mt"]) for r in frag.sheets["emission_history"]] == [
        (2020, "CO2", 120.0), (2021, "CO2", 110.0), (2022, "CO2", 100.0), (2022, "All GHG", 105.0)]


def test_a_stated_cut_of_the_baseline_in_tonnes() -> None:
    gc, = _run(ClimateWatchLimit(), STATED).sheets["global_constraints"]
    assert gc["constant"] == 40_000_000.0  # 100 Mt x (1 - 0.6)
    assert gc["name"] == "co2_limit_2035"
    assert gc["type"] == "primary_energy" and gc["carrier_attribute"] == "co2_emissions" and gc["sense"] == "<="


@pytest.mark.parametrize("gone", list(STATED))
def test_a_limit_without_an_input_is_refused_by_name(gone: str) -> None:
    label = {"sector": "Sector", "base_year": "Baseline year", "target_year": "Target year", "reduction_pct": "Reduction vs baseline"}[gone]
    with pytest.raises(ValueError, match=rf"not given: {label}.*Enter it in Data import"):
        _run(ClimateWatchLimit(), {k: v for k, v in STATED.items() if k != gone})


def test_a_baseline_year_the_source_does_not_have_is_refused() -> None:
    with pytest.raises(ValueError, match=r"no emissions of 2025.*2020 to 2022"):
        _run(ClimateWatchLimit(), {**STATED, "base_year": 2025})
