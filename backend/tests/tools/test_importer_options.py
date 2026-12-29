"""What the user states in the settings of an importer is what the import applies; what was left out or replaced is said."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import MultiPolygon, box

from backend.app.hook_registry.table import use
from backend.tools.data.combine import combine_fragments, combine_previews
from backend.tools.data.context import ImportContext
from backend.tools.data.databases import kpg193, osm, osm_powerplants, wri_gppd
from backend.tools.data.databases.climatewatch_policy import ClimateWatchLimit
from backend.tools.data.databases.elexon import ElexonDemand, ElexonRenewable
from backend.tools.data.databases.ember_history import rows_from_payload
from backend.tools.data.databases.entsoe_generation_profile import EntsoeGenerationProfile
from backend.tools.data.databases.entsoe_load import zone_of
from backend.tools.data.databases.kpg193 import family
from backend.tools.data.databases.openmeteo_demand.demand import mean_shape
from backend.tools.data.databases.openmeteo_renewable import turbine_cf
from backend.tools.data.databases.worldbank_demand import WorldBankDemand
from backend.tools.data.demand_store import store
from backend.tools.data.entries import by_step, number, pairs, step_note
from backend.tools.data.protocol import ConvertOptions, FetchResult, Region, WorkbookFragment

LAND = Region("GBR", "Land", box(0.0, 50.0, 2.0, 52.0))


class Http:
    def __init__(self, body: Any) -> None:
        self.body = body

    async def get_json(self, url: str, **_kw: Any) -> Any:
        return self.body

    async def get_bytes(self, url: str, **_kw: Any) -> bytes:
        return self.body.encode()

    async def post_text(self, url: str, **_kw: Any) -> str:
        return json.dumps(self.body)


def fetch(db: Any, filters: dict[str, Any], body: Any, region: Region = LAND) -> FetchResult:
    return asyncio.run(db.fetch(region, filters, ImportContext(secrets={}, http=Http(body))))


def test_entries_keep_zero_and_refuse_what_cannot_be_read() -> None:
    assert (number({"a": 0}, "a", 5.0), number({"a": ""}, "a", 5.0), number({"a": "-2"}, "a", 5.0)) == (0.0, 5.0, -2.0)
    assert pairs({"m": "a b = c, d=e"}, "m") == {"a b": "c", "d": "e"}
    with pytest.raises(ValueError, match="a: 'x'"):
        number({"a": "x"}, "a", 5.0)
    with pytest.raises(ValueError, match="not of the form"):
        pairs({"m": "a"}, "m")


def test_hourly_mean_or_as_published() -> None:
    points = [(datetime(2030, 1, 1, 0, 0), 10.0), (datetime(2030, 1, 1, 0, 30), 20.0)]
    assert by_step(points, {"resolution": "hour"}) == [("2030-01-01T00:00:00", 15.0)]
    published = by_step(points, {})
    assert published == [("2030-01-01T00:00:00", 10.0), ("2030-01-01T00:30:00", 20.0)]
    assert "0.5 h" in step_note([s for s, _ in published])[0]


def test_wind_at_the_hub() -> None:
    """8 m/s at 100 m was 8 * 0.1^(1/7) at the 10 m of the source; at the hub that is times 10^0.2."""
    at_hub = use("upstream.at_hub")
    np.testing.assert_allclose(at_hub([8.0], 10.0, 100.0, 0.2), [8.0 * 0.1 ** (1 / 7) * 10**0.2], rtol=1e-12)
    np.testing.assert_allclose(at_hub([8.0], 10.0), [8.0 * 0.1 ** (1 / 7)], rtol=1e-12)  # no hub height: the speed at the measured height
    with pytest.raises(ValueError):
        at_hub([8.0], 10.0, 0.0)


def test_the_turbine_the_user_states() -> None:
    """Below 4 nothing, 8 is (8^3 - 4^3) / (10^3 - 4^3), 10 full, above 20 nothing."""
    turbine = {"cut_in": 4, "rated_speed": 10, "cut_out": 20}
    np.testing.assert_allclose(turbine_cf([3.0, 8.0, 10.0, 21.0], "open-meteo", turbine), [0.0, 448 / 936, 1.0, 0.0], atol=1e-9)


def test_demand_follows_the_mean_response_of_the_points() -> None:
    """Points at 28 and 8 degrees, comfort 18: 0.5 + (0.03 * 10 + 0.02 * 10) / 2 = 0.75; both at 18: 0.5. Mean 1: 1.2 and 0.8."""
    np.testing.assert_allclose(mean_shape([[28.0, 18.0], [8.0, 18.0]], 0.5, 0.03, 0.02, 18.0), [1.2, 0.8], rtol=1e-12)


def test_climate_target_for_each_period() -> None:
    body = {"data": [{"sector": "Industry", "gas": "CO2", "emissions": [{"year": 2020, "value": 100.0}]}]}
    asked = {"other_sector": "Industry", "base_year": 2020, "by_period": "2030: 40, 2040: 110"}
    db = ClimateWatchLimit()
    result = fetch(db, asked, body)
    rows = db.to_sheets(result, ConvertOptions()).sheets["global_constraints"]
    assert [(r["investment_period"], r["constant"]) for r in rows] == [(2030, pytest.approx(60e6)), (2040, pytest.approx(-10e6))]
    said = " ".join(db.preview(result).notes)
    assert "below 0" in said
    with pytest.raises(ValueError, match="It has: Industry"):
        fetch(db, {**asked, "other_sector": "Ships"}, body)
    with pytest.raises(ValueError, match="no time to emit"):
        db.preview(fetch(db, {**asked, "by_period": "", "target_year": 2030, "reduction_pct": 40, "window_hours": 0}, body))


def test_half_hours_of_great_britain() -> None:
    body = {"data": [{"startTime": f"2024-01-01T00:{m}:00Z", "initialDemandOutturn": v} for m, v in (("00", 10), ("30", 30))]}
    db, day = ElexonDemand(), {"date_from": "2024-01-01", "date_to": "2024-01-01"}
    assert [r["GBR_demand"] for r in db.to_sheets(fetch(db, {**day, "resolution": "hour"}, body), ConvertOptions()).sheets["loads-p_set"]] == [20.0]
    assert [r["GBR_demand"] for r in db.to_sheets(fetch(db, day, body), ConvertOptions()).sheets["loads-p_set"]] == [10.0, 30.0]


def test_own_capacity_and_fuel_type_of_great_britain() -> None:
    body = {"data": [{"startTime": "2024-01-01T00:00:00Z", "data": [{"psrType": "Wind Onshore", "quantity": 5}, {"psrType": "Nuclear", "quantity": 4}]}]}
    db = ElexonRenewable()
    frag = db.to_sheets(fetch(db, {"date_from": "2024-01-01", "date_to": "2024-01-01", "own_capacity": "onwind = 20", "carrier_map": "Nuclear = nuclear"}, body), ConvertOptions())
    assert frag.sheets["generators-p_max_pu"][0] == {"snapshot": "2024-01-01T00:00:00", "GBR_onwind": 0.25}  # nuclear has no capacity and is left out


def test_generation_above_the_capacity_is_said_or_kept() -> None:
    payload = {"iso": "DEU", "eic": "x", "zone_name": "z", "date_from": "a", "date_to": "b", "capacity": {"B19": 10.0},
               "gen_hourly": {"B19": [("2023-01-01T00:00:00", 12.0)]}}
    db = EntsoeGenerationProfile()
    cut = db._profiles(FetchResult("x", LAND, {}, payload))
    assert cut[2][0]["gen_DEU_onwind"] == 1.0 and "cut to 1" in " ".join(cut[3])
    assert db._profiles(FetchResult("x", LAND, {"above_one": True}, payload))[2][0]["gen_DEU_onwind"] == 1.2
    assert db._profiles(FetchResult("x", LAND, {"own_capacity": "onwind = 24"}, payload))[2][0]["gen_DEU_onwind"] == 0.5


def test_a_zone_by_its_own_code() -> None:
    assert zone_of("DNK", {"zone_eic": "10YDK-1--------W"})[0] == "10YDK-1--------W"
    with pytest.raises(ValueError, match="Zone EIC code"):
        zone_of("SRB", {})


def test_ember_fuel_under_an_own_name() -> None:
    data = [{"series": "Other fossil", "date": "2023-01", "generation_twh": 1.0, "is_aggregate_series": False}]
    assert {r["carrier"] for r in rows_from_payload(data)} == {"other_fossil"}
    assert {r["carrier"] for r in rows_from_payload(data, {"other fossil": "gas"})} == {"gas"}


def test_a_year_without_data_is_said_and_not_replaced() -> None:
    db = WorldBankDemand()
    result = FetchResult("w", LAND, {"year": 2030}, {"kwh": {2014: 8760.0}, "pop": {2014: 1000.0}, "year": 2030})
    preview = db.preview(result)
    assert "No data for 2030" in " ".join(preview.notes) and preview.counts["loads"] == 0


def test_wri_carriers_and_what_was_left_out() -> None:
    wri_gppd._CACHED_CSV = None
    head = "country,name,gppd_idnr,capacity_mw,latitude,longitude,primary_fuel,commissioning_year,owner\n"
    body = head + "GBR,A,1,10,51,1,Petcoke,,\nGBR,B,2,20,51,1,Peat,,\nGBR,C,3,30,,,Coal,,\nGBR,D,4,,51,1,Coal,,\n"
    try:
        result = fetch(wri_gppd.build(), {"carrier_map": "petcoke = oil"}, body)
    finally:
        wri_gppd._CACHED_CSV = None
    assert [p["carrier"] for p in result.payload["plants"]] == ["oil", "Peat"]
    said = " ".join(wri_gppd.build().preview(result).notes)
    assert "without coordinates" in said and "without a capacity" in said


def test_plants_of_openstreetmap() -> None:
    def plant(i: int, **tags: str) -> dict[str, Any]:
        return {"type": "node", "id": i, "lat": 51.0, "lon": 1.0, "tags": {"power": "plant", **tags}}

    body = {"elements": [plant(1, **{"plant:source": "coal;biomass", "plant:output:electricity": "500"}), plant(2, **{"plant:source": "wind"})]}
    db = osm_powerplants.build()
    plain = fetch(db, {"mixed_sources": "first"}, body)
    assert [(p["carrier"], p["p_nom"]) for p in plain.payload["plants"]] == [("coal", None), ("wind", None)]
    said = " ".join(db.preview(plain).notes)
    assert "'500'" in said and "several sources" in said
    stated = fetch(db, {"unitless": "MW", "mixed_sources": "all", "min_capacity_mw": 100, "sources": ["biomass"]}, body)
    assert [(p["carrier"], p["p_nom"]) for p in stated.payload["plants"]] == [("coal+biomass", 500.0)]
    assert len(fetch(db, {"min_capacity_mw": 100, "keep_untagged": True}, body).payload["plants"]) == 2


def test_islands_are_asked_for_or_said_to_be_left_out() -> None:
    land = MultiPolygon([box(0, 50, 2, 52), box(5, 50, 6, 51)])
    assert osm.build_query(land, False, True).count('"power"="line"') == 1
    assert osm.build_query(land, False, True, every_part=True).count('"power"="line"') == 2
    assert "1 other part(s)" in osm.region_note(land, {"region_parts": "largest"})[0] and not osm.region_note(land, {})


def test_own_line_types_and_lines_left_out() -> None:
    line = {"type": "way", "id": 7, "nodes": [1, 2], "tags": {"power": "line", "voltage": "154000"},
            "geometry": [{"lat": 51.0, "lon": 1.0}, {"lat": 51.0, "lon": 1.5}]}
    short = {**line, "id": 8, "nodes": [3, 4], "geometry": [{"lat": 51.0, "lon": 1.0}, {"lat": 51.0, "lon": 1.001}]}
    db = osm.build()
    result = fetch(db, {"line_types": "154 = my type", "add_line_endings": True, "cluster_substations": True, "cluster_eps_km": 0.5, "snap_max_km": 1}, {"elements": [line, short]})
    assert [r["type"] for r in result.payload["sheets"]["lines"]] == ["my type"]
    assert "same bus" in " ".join(db.preview(result).notes)


def test_kpg193_costs_in_the_project_currency() -> None:
    """c1 = 50, c2 = 0.1, start 1000 in the source's currency, 0.7 of the project's for one: 35, 0.07 and 700."""
    unit = ([{"bus": 1, "Pmax": 100, "Pmin": 40, "status": 1, "gen_fuel": "coal"}], [{"c1": 50, "c2": 0.1, "startup": 1000, "shutdown": 0}], [{}])
    plain = kpg193._build_thermal_generators(*unit)[0]
    assert (plain["marginal_cost"], plain["committable"], "marginal_cost_quadratic" in plain) == (50, False, False)
    stated = kpg193._build_thermal_generators(*unit, options={"cost_factor": 0.7, "quadratic_costs": True, "committable": True})[0]
    np.testing.assert_allclose([stated["marginal_cost"], stated["marginal_cost_quadratic"], stated["start_up_cost"]], [35.0, 0.07, 700.0], rtol=1e-12)
    assert stated["committable"] is True


def test_pumped_storage_losses_both_ways_generate_the_same_energy() -> None:
    """0.81 round trip and 600 MWh to generate at 100 MW: 0.9 each way, 600 / 0.9 MWh in the reservoir."""
    units = [{"gen_type": "psh", "unit_id": "1", "group_id": "g", "bus_id": "1", "gen_pmax_mw": "100", "pump_pmax_mw": "110", "efficiency_ratio": "0.81"}]
    groups = [{"group_id": "g", "available_energy_mwh": "600"}]
    one, both = (family._build_storage_units(units, groups, "s", way)[0] for way in (False, True))
    np.testing.assert_allclose([one["efficiency_store"], one["efficiency_dispatch"], one["max_hours"]], [0.81, 1, 6.0], rtol=1e-12)
    np.testing.assert_allclose([both["efficiency_store"], both["efficiency_dispatch"], both["max_hours"]], [0.9, 0.9, 6.0 / 0.9], rtol=1e-12)


def test_the_window_of_the_profiles_is_said() -> None:
    edition = kpg193.KPG193.default
    asked = {"profile_start": "2019-12-30", "profile_days": 5}
    said = " ".join(family.window_notes(asked, edition, family._resolve_profile_window(asked, edition)))
    assert "2019" in said and "5 days asked" in said
    with pytest.raises(ValueError, match="at least 1 day"):
        family._resolve_profile_window({**asked, "profile_days": 0}, edition)


def test_two_datasets_that_disagree_are_named() -> None:
    fragments = [WorkbookFragment(sheets={"carriers": [{"name": "gas", "co2_emissions": v}]}) for v in (0.2, 0.18)]
    merged = combine_fragments(fragments, source_id="s", country_iso="GBR", country_name="Land", filters={}, dataset_ids=["a", "b"])
    assert merged.sheets["carriers"] == [{"name": "gas", "co2_emissions": 0.2}]
    assert "co2_emissions of gas" in combine_previews(merged, []).notes[0]


def test_what_the_demand_database_stores() -> None:
    times = pd.to_datetime(["2020-01-01T00:00Z", "2020-01-01T00:30Z", "2020-01-01T01:00Z"])
    frame = pd.DataFrame({"timestamp": times, "load_mw": [10.0, 30.0, -5.0], "source_url": "u"})
    plain, rejected = store.validate_frame(frame)
    assert (list(plain["load_mw"]), rejected) == ([10.0], {"negative": 1, "not_on_the_hour": 1})
    kept, rejected = store.validate_frame(frame, checks=store.Checks(lowest_mw=None, off_hour="mean"))
    assert (list(kept["load_mw"]), rejected) == ([20.0, -5.0], {})
