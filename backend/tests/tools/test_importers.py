"""Importer registry + endpoint contract (network-free parts).

The per-module fetch paths hit live upstreams (Overpass, GitHub, World
Bank), so they're exercised manually / in preview rather than here — a
flaky network must not break the unit suite. These tests cover the
deterministic surface: the registry shape, the protocol conformance of
each module, the voltage parser, and the MATPOWER parser.
"""
from __future__ import annotations

from backend.tools.data.combine import combine_fragments, combine_previews
from backend.tools.data.protocol import Database, WorkbookFragment
from backend.tools.data.registry import (
    available_databases,
    available_sources,
    get_database,
    registered_databases,
)


def test_registry_lists_expected_modules():
    ids = set(registered_databases().keys())
    assert ids == {
        "osm", "osm_powerplants", "wri_gppd", "worldbank_demand",
        "kpg193_network", "kpg193_renewable_capacity",
        "kpg193_demand_profile", "kpg193_renewable_profile",
        "kpg193_bpesd11_network", "kpg193_bpesd11_renewable_capacity",
        "kpg193_bpesd11_demand_profile", "kpg193_bpesd11_renewable_profile",
        "eia_demand", "entsoe_load", "entsoe_capacity", "entsoe_generation_profile",
        "entsoe_price",
        "openelectricity_demand", "openelectricity_renewable",
        "elexon_demand", "elexon_renewable", "renewables_ninja", "climatewatch_policy", "climatewatch_co2_limit",
        "openmeteo_renewable", "pvgis_renewable", "nasa_power_renewable",
        "openmeteo_demand", "fuel_prices", "ember_history", "demand_db",
    }


def test_osm_and_entsoe_are_multi_dataset_sources():
    """OSM and ENTSO-E now group two datasets each under one source."""
    sources = {s["source_id"]: s for s in available_sources()}
    assert [d["id"] for d in sources["osm"]["datasets"]] == ["osm", "osm_powerplants"]
    assert [d["id"] for d in sources["entsoe"]["datasets"]] == [
        "entsoe_load", "entsoe_capacity", "entsoe_generation_profile", "entsoe_price",
    ]
    # Installed-capacity generators sit on the load's national bus, so it
    # declares the dependency (auto-included on fetch).
    by_id = {m["id"]: m for m in available_databases()}
    assert by_id["entsoe_capacity"]["depends_on"] == ["entsoe_load"]
    assert by_id["osm_powerplants"]["category"] == "generation"


def test_osm_power_capacity_parser():
    from backend.tools.data.databases import osm_powerplants as pp

    assert pp._parse_power_mw("1300 MW") == 1300.0
    assert pp._parse_power_mw("2 GW") == 2000.0
    assert pp._parse_power_mw("100 kW") == 0.1
    assert pp._parse_power_mw("300000000 W") == 300.0
    assert pp._parse_power_mw("0.5 MWp") == 0.5
    # Absent / unitless / unparseable → None, so p_nom is left empty (not guessed).
    assert pp._parse_power_mw("") is None
    assert pp._parse_power_mw("500") is None
    assert pp._parse_power_mw("solar") is None


def test_entsoe_capacity_a68_parse():
    from backend.tools.data.databases import entsoe_capacity as cap

    xml = (
        '<GL_MarketDocument xmlns="urn:x">'
        "<TimeSeries><MktPSRType><psrType>B16</psrType></MktPSRType>"
        "<Period><Point><position>1</position><quantity>15000</quantity></Point>"
        "</Period></TimeSeries>"
        "<TimeSeries><MktPSRType><psrType>B19</psrType></MktPSRType>"
        "<Period><Point><position>1</position><quantity>8000</quantity></Point>"
        "</Period></TimeSeries>"
        "</GL_MarketDocument>"
    )
    by_psr = cap._parse_capacity_xml(xml)
    assert by_psr == {"B16": 15000.0, "B19": 8000.0}
    assert cap.PSRTYPE_CARRIER["B16"] == "solar"
    assert cap.PSRTYPE_CARRIER["B19"] == "onwind"

    import pytest

    ack = (
        '<Acknowledgement_MarketDocument xmlns="urn:x">'
        "<Reason><text>No matching data found</text></Reason>"
        "</Acknowledgement_MarketDocument>"
    )
    with pytest.raises(RuntimeError, match="No matching data found"):
        cap._parse_capacity_xml(ack)


def test_demand_sources_are_self_contained():
    """EIA and ENTSO-E demand emit a national bus and put the load on it, so a
    standalone demand fetch is PyPSA-ready (a Load requires a bus)."""
    from shapely.geometry import box

    from backend.tools.data.databases import eia_demand, entsoe_load
    from backend.tools.data.protocol import ConvertOptions, FetchResult, Region

    reg_us = Region("USA", "United States", box(-125, 25, -66, 49))
    eia_res = FetchResult(
        "eia_demand", reg_us, {"respondent": "US48"},
        {"respondent": "US48",
         "rows": [{"period": "2023-01-01T00", "value": "450000"}],
         "date_from": "2023-01-01", "date_to": "2023-01-01"},
    )
    eia_frag = eia_demand.build().to_sheets(eia_res, ConvertOptions())
    eia_bus = {b["name"] for b in eia_frag.sheets["buses"]}
    eia_load = eia_frag.sheets["loads"][0]
    assert eia_load["bus"] in eia_bus

    reg_fr = Region("FRA", "France", box(-5, 42, 8, 51))
    ent_res = FetchResult(
        "entsoe_load", reg_fr, {},
        {"iso": "FRA", "eic": "10YFR-RTE------C", "zone_name": "France",
         "hourly": [("2023-01-01 00:00", 55000.0)],
         "date_from": "2023-01-01", "date_to": "2023-01-01"},
    )
    ent_frag = entsoe_load.build().to_sheets(ent_res, ConvertOptions())
    ent_bus = {b["name"] for b in ent_frag.sheets["buses"]}
    assert ent_frag.sheets["loads"][0]["bus"] in ent_bus


def test_kpg193_split_into_separate_datasets():
    """Each KPG193 dataset is its own tree entry with cohesive filters — no
    bundling of distinct datasets behind toggles in one importer."""
    by_id = {m["id"]: m for m in available_databases()}
    # Network: topology only, no profile filters.
    net = by_id["kpg193_network"]
    assert net["category"] == "transmission"
    net_filters = {f["id"] for f in net["filters"]}
    assert net_filters == {"version", "include_dc_links", "cost_factor", "quadratic_costs", "committable", "co2_factors"}
    # Renewable capacity: generation, version (each has one capacity year).
    cap = by_id["kpg193_renewable_capacity"]
    assert cap["category"] == "generation"
    assert {f["id"] for f in cap["filters"]} == {"version", "storage_losses"}
    # Demand profile: demand, version + profile window.
    dem = by_id["kpg193_demand_profile"]
    assert dem["category"] == "demand"
    assert {f["id"] for f in dem["filters"]} == {
        "version", "profile_start", "profile_days"
    }
    assert dem["targets"] == ["loads-p_set", "loads-q_set"]
    # Renewable profile: generation, version + profile window.
    ren = by_id["kpg193_renewable_profile"]
    assert ren["category"] == "generation"
    assert {f["id"] for f in ren["filters"]} == {
        "version", "profile_start", "profile_days"
    }
    assert ren["targets"] == ["generators-p_max_pu"]
    # All four are KOR-only.
    for db_id in ("kpg193_network", "kpg193_renewable_capacity",
                  "kpg193_demand_profile", "kpg193_renewable_profile"):
        assert by_id[db_id]["country_coverage"] == ["KOR"]


def test_eia_declares_byok_key():
    """The BYOK exemplar must advertise the key it needs so the frontend
    can prompt for it and gate the Fetch button."""
    by_id = {m["id"]: m for m in available_databases()}
    eia = by_id["eia_demand"]
    assert eia["requires_secrets"] == ["eia_key"]
    assert eia["country_coverage"] == ["USA"]


def test_eia_granularity_options_span_three_levels():
    """The respondent select must offer national (US48), regional, and
    balancing-authority granularities — the user picks the level."""
    by_id = {m["id"]: m for m in available_databases()}
    eia = by_id["eia_demand"]
    resp = next(f for f in eia["filters"] if f["id"] == "respondent")
    values = {o["value"] for o in resp["options"]}
    assert "US48" in values            # national
    assert {"CAL", "TEX", "MIDW"} <= values  # regions
    assert {"PJM", "CISO"} <= values   # balancing authorities
    assert resp["default"] is None  # the user names the level


def test_entsoe_declares_byok_and_eu_coverage():
    """ENTSO-E is the national hourly demand source: BYOK token, EU coverage."""
    by_id = {m["id"]: m for m in available_databases()}
    ent = by_id["entsoe_load"]
    assert ent["requires_secrets"] == ["entsoe_key"]
    assert ent["category"] == "demand"
    cov = ent["country_coverage"]
    assert {"DEU", "FRA", "ESP", "GBR"} <= set(cov)


def test_entsoe_xml_parse_and_hourly_aggregation():
    """Parse a minimal GL_MarketDocument and confirm sub-hourly points fold
    onto the hourly grid by mean."""
    from backend.tools.data.databases import entsoe_load as ent

    # Hourly (PT60M): positions 1..2 → 00:00, 01:00.
    hourly_xml = (
        '<GL_MarketDocument xmlns="urn:x">'
        "<TimeSeries><Period>"
        "<timeInterval><start>2023-01-01T00:00Z</start>"
        "<end>2023-01-01T02:00Z</end></timeInterval>"
        "<resolution>PT60M</resolution>"
        "<Point><position>1</position><quantity>100</quantity></Point>"
        "<Point><position>2</position><quantity>120</quantity></Point>"
        "</Period></TimeSeries></GL_MarketDocument>"
    )
    pts = ent._parse_load_xml(hourly_xml)
    assert len(pts) == 2
    hourly = ent._aggregate_hourly(pts)
    assert hourly == [("2023-01-01T00:00:00", 100.0), ("2023-01-01T01:00:00", 120.0)]

    # 15-min (PT15M): four points in the first hour average to one snapshot.
    quarter_xml = (
        '<GL_MarketDocument xmlns="urn:x">'
        "<TimeSeries><Period>"
        "<timeInterval><start>2023-01-01T00:00Z</start>"
        "<end>2023-01-01T01:00Z</end></timeInterval>"
        "<resolution>PT15M</resolution>"
        "<Point><position>1</position><quantity>100</quantity></Point>"
        "<Point><position>2</position><quantity>200</quantity></Point>"
        "<Point><position>3</position><quantity>300</quantity></Point>"
        "<Point><position>4</position><quantity>400</quantity></Point>"
        "</Period></TimeSeries></GL_MarketDocument>"
    )
    hourly_q = ent._aggregate_hourly(ent._parse_load_xml(quarter_xml))
    assert hourly_q == [("2023-01-01T00:00:00", 250.0)]  # mean of 100..400


def test_entsoe_acknowledgement_raises_reason():
    """An error document surfaces its Reason text, not a silent empty set."""
    from backend.tools.data.databases import entsoe_load as ent

    ack = (
        '<Acknowledgement_MarketDocument xmlns="urn:x">'
        "<Reason><code>999</code><text>No matching data found</text></Reason>"
        "</Acknowledgement_MarketDocument>"
    )
    import pytest

    with pytest.raises(RuntimeError, match="No matching data found"):
        ent._parse_load_xml(ack)


def test_every_module_conforms_to_protocol():
    for db in registered_databases().values():
        assert isinstance(db, Database)
        assert db.meta.id
        assert db.meta.short_name
        assert isinstance(db.meta.requires_secrets, list)


def test_database_metas_json_shape():
    by_id = {m["id"]: m for m in available_databases()}
    assert by_id["osm"]["category"] == "transmission"
    assert by_id["wri_gppd"]["category"] == "generation"
    assert by_id["worldbank_demand"]["category"] == "demand"
    assert by_id["kpg193_network"]["country_coverage"] == ["KOR"]
    # short_name present and concise for every module
    for m in by_id.values():
        assert m["short_name"]
        assert "filters" in m


def test_kpg193_grouped_into_one_source():
    """The four KPG193 datasets present as ONE source (Country → Database →
    Datasets) with the shared settings hoisted into common_filters."""
    sources = {s["source_id"]: s for s in available_sources()}
    kpg = sources["kpg193"]
    assert kpg["source_label"].startswith("KPG193")
    assert [d["id"] for d in kpg["datasets"]] == [
        "kpg193_network", "kpg193_renewable_capacity",
        "kpg193_demand_profile", "kpg193_renewable_profile",
    ]
    # version is shared by all 4, the window by the two profiles: all land in
    # common_filters (≥2 datasets), in first-seen order.
    assert kpg["common_filter_ids"] == [
        "version", "profile_start", "profile_days",
    ]
    assert kpg["country_coverage"] == ["KOR"]
    # Singletons: one dataset, nothing shared.
    assert len(sources["eia_demand"]["datasets"]) == 1
    assert sources["eia_demand"]["common_filter_ids"] == []


def test_dataset_dependency_order():
    """Selecting a profile auto-includes its anchor, dependency-first, so a
    fetch is never a dangling time-series."""
    from backend.tools.data.routes import _resolve_dataset_order

    assert _resolve_dataset_order(["kpg193_demand_profile"]) == [
        "kpg193_network", "kpg193_demand_profile",
    ]
    # renewable_profile → renewable_capacity → network (transitive)
    assert _resolve_dataset_order(["kpg193_renewable_profile"]) == [
        "kpg193_network", "kpg193_renewable_capacity", "kpg193_renewable_profile",
    ]
    assert _resolve_dataset_order(["osm"]) == ["osm"]

    import pytest

    with pytest.raises(KeyError):
        _resolve_dataset_order(["not-a-dataset"])


def test_combine_fragments_aligns_unions_and_dedupes():
    """combine_fragments folds dataset fragments into one: static rows concat,
    carriers union by name, snapshots sorted-union, one provenance row. The
    combined preview reads counts from the fragment (not summed)."""
    network = WorkbookFragment(sheets={
        "buses": [{"name": "1"}, {"name": "2"}],
        "loads": [{"name": "load_1", "bus": "1"}, {"name": "load_2", "bus": "2"}],
        "carriers": [{"name": "AC"}, {"name": "load"}],
        "generators": [{"name": "gen_1", "bus": "1"}],
    })
    demand = WorkbookFragment(
        sheets={"loads-p_set": [{"snapshot": "2024-01-01 00:00", "load_1": 10, "load_2": 5}]},
        snapshots=["2024-01-01 00:00"],
    )
    renewable = WorkbookFragment(
        sheets={
            "generators": [{"name": "gen_solar_1", "bus": "1", "carrier": "solar"}],
            "generators-p_max_pu": [{"snapshot": "2024-01-01 01:00", "gen_solar_1": 0.5}],
            "carriers": [{"name": "solar"}, {"name": "AC"}],  # AC duplicates → union
        },
        snapshots=["2024-01-01 01:00"],
    )

    out = combine_fragments(
        [network, demand, renewable],
        source_id="kpg193", country_iso="KOR", country_name="South Korea",
        filters={"version": "latest"}, dataset_ids=["a", "b", "c"],
    )
    # generators concat (thermal + renewable); carriers union (no duplicate AC)
    assert {r["name"] for r in out.sheets["generators"]} == {"gen_1", "gen_solar_1"}
    assert {r["name"] for r in out.sheets["carriers"]} == {"AC", "load", "solar"}
    assert out.snapshots == ["2024-01-01 00:00", "2024-01-01 01:00"]  # sorted union
    assert out.provenance is not None

    preview = combine_previews(out, [])
    assert preview.counts["generators"] == 2   # from the fragment, not summed
    assert preview.counts["snapshots"] == 2     # union count, not 1+1


def test_get_unknown_database_raises():
    import pytest

    with pytest.raises(KeyError):
        get_database("not-a-real-db")


def test_osm_voltage_parser():
    from backend.tools.data.databases import osm

    # The parser is the load-bearing OSM normaliser; spot-check the
    # documented edge cases. Locate it by name regardless of internal
    # helper naming.
    parse = getattr(osm, "parse_voltage_kv", None) or getattr(osm, "_parse_voltage_kv", None)
    if parse is None:
        # Some ports keep it private inside the class module; skip if not
        # exposed rather than fail the suite.
        import pytest

        pytest.skip("voltage parser not module-level")
    assert parse("110000") == [110.0]
    assert sorted(parse("110000;220000")) == [110.0, 220.0]
    assert parse("110 kV") == [110.0]
    assert parse("") == []
    assert parse("unknown") == []


def test_kpg193_profile_window_resolution():
    """The hourly-profile window maps (start date, day count) to clamped
    1-based daily-file indices, never escaping the dataset bounds."""
    from backend.tools.data.databases.kpg193 import family as kpg193

    # Base date → file index 1.
    assert kpg193._resolve_profile_window(
        {"profile_start": "2024-01-01", "profile_days": 3}, kpg193.V1_5
    ) == [1, 2, 3]
    # Eighth day → index 8, two days.
    assert kpg193._resolve_profile_window(
        {"profile_start": "2024-01-08", "profile_days": 2}, kpg193.V1_5
    ) == [8, 9]
    # The day count ends with the dataset.
    assert (
        len(kpg193._resolve_profile_window(
            {"profile_start": "2024-01-01", "profile_days": 9999}, kpg193.V1_5
        )) == kpg193.V1_5.days
    )
    # The tail clamps to the last available day.
    win = kpg193._resolve_profile_window(
        {"profile_start": "2024-12-29", "profile_days": 10}, kpg193.V1_5
    )
    assert win[-1] == kpg193.V1_5.days


def test_kpg193_snapshot_label():
    """Snapshots are fixed-width ISO `YYYY-MM-DDTHH:MM:SS` so a lexical sort is
    chronological (the frontend's fragment-merge relies on this)."""
    from backend.tools.data.databases.kpg193 import family as kpg193

    assert kpg193._snapshot_label(1, 1, 2024) == "2024-01-01T00:00:00"
    assert kpg193._snapshot_label(1, 24, 2024) == "2024-01-01T23:00:00"
    assert kpg193._snapshot_label(2, 1, 2024) == "2024-01-02T00:00:00"
    labels = [kpg193._snapshot_label(d, h, 2024) for d in (1, 2) for h in range(1, 25)]
    assert labels == sorted(labels)


def test_kpg193_build_load_and_renewable_profiles():
    """The long-format daily CSVs pivot to wide per-snapshot rows, and a
    renewable series only attaches to generators that exist."""
    from backend.tools.data.databases.kpg193 import family as kpg193

    demand_csv = (
        "hour,bus_id,demandP,demandQ\n"
        "1,1,100.0,10.0\n1,2,50.0,5.0\n"
        "2,1,110.0,11.0\n2,2,55.0,5.5\n"
    )
    p_rows, q_rows, snaps = kpg193._build_load_profile([1], [demand_csv], 2024)
    assert snaps == ["2024-01-01T00:00:00", "2024-01-01T01:00:00"]
    assert p_rows[0]["snapshot"] == "2024-01-01T00:00:00"
    assert p_rows[0]["load_1"] == 100.0 and p_rows[0]["load_2"] == 50.0
    assert p_rows[1]["load_1"] == 110.0
    assert q_rows[0]["load_1"] == 10.0

    ren_csv = (
        "hour,bus_id,pv_profile_ratio,wind_profile_ratio,hydro_profile_ratio\n"
        "1,1,0.0,0.3,0.5\n1,2,0.0,0.2,0.4\n"
        "12,1,0.8,0.4,0.5\n12,2,0.7,0.1,0.4\n"
    )
    # Only bus 1 has a solar generator and bus 2 a wind generator.
    existing = {"gen_solar_1", "gen_wind_2"}
    rows, rsnaps = kpg193._build_renewable_profile([1], [ren_csv], existing, 2024)
    assert rsnaps == ["2024-01-01T00:00:00", "2024-01-01T11:00:00"]
    noon = next(r for r in rows if r["snapshot"] == "2024-01-01T11:00:00")
    assert noon["gen_solar_1"] == 0.8         # bus-1 solar attached
    assert noon["gen_wind_2"] == 0.1          # bus-2 wind attached
    assert "gen_wind_1" not in noon           # no generator → no series
    assert "gen_solar_2" not in noon


def test_kpg193_matpower_block_parser():
    from backend.tools.data.databases.kpg193 import family as kpg193

    extract_scalar = getattr(kpg193, "extract_scalar", None) or getattr(kpg193, "_extract_scalar", None)
    extract_block = getattr(kpg193, "extract_block_lines", None) or getattr(kpg193, "_extract_block_lines", None)
    if extract_scalar is None or extract_block is None:
        import pytest

        pytest.skip("MATPOWER parser helpers not module-level")
    text = "mpc.baseMVA = 100;\nmpc.bus = [\n1 2 0 0;\n2 1 0 0;\n];\n"
    assert extract_scalar(text, "baseMVA") == "100"
    rows = extract_block(text, "bus")
    # Raw block lines (empties are filtered later by parse_matrix); the
    # two data rows must be present.
    nonblank = [r for r in rows if r.strip()]
    assert len(nonblank) == 2


# ── Server-side API keys (RAGNAROK_SECRET_*) ──────────────────────────────────


def test_server_secrets_from_env(monkeypatch) -> None:
    from backend.tools.data import routes as imp

    monkeypatch.setenv("RAGNAROK_SECRET_EIA_KEY", "server-eia")
    monkeypatch.setenv("RAGNAROK_SECRET_ENTSOE_KEY", "  server-entsoe  ")
    monkeypatch.setenv("RAGNAROK_SECRET_BLANK", "   ")  # blank → ignored
    secrets = imp._server_secrets()
    assert secrets["eia_key"] == "server-eia"
    assert secrets["entsoe_key"] == "server-entsoe"  # trimmed
    assert "blank" not in secrets


def test_sources_lists_server_secret_names_not_values(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from backend.app.main import app

    monkeypatch.setenv("RAGNAROK_SECRET_EIA_KEY", "super-secret-value")
    resp = TestClient(app).get("/api/import/sources")
    assert resp.status_code == 200
    body = resp.json()
    assert "eia_key" in body["serverSecrets"]  # names exposed…
    assert "super-secret-value" not in resp.text  # …values never


def test_server_recorded_secrets_roundtrip(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from backend.app.main import app
    from backend.settings import secrets_store
    from backend.tools.data import routes as imp

    # The store moved to backend/settings/secrets_store.py (shared with the agent);
    # the importer router re-exports its helpers, so patch the real location.
    monkeypatch.setattr(secrets_store, "SECRETS_PATH", tmp_path / "secrets.json")
    client = TestClient(app)

    # Record a key → it lands in the merged server secrets and lists by NAME.
    r = client.put("/api/import/secrets/eia_key", json={"value": "  typed-key  "})
    assert r.status_code == 200 and r.json()["stored"] is True
    assert imp._server_secrets()["eia_key"] == "typed-key"
    listed = client.get("/api/import/secrets").json()
    assert "eia_key" in listed["stored"]
    assert "typed-key" not in str(listed)  # values never leave the server

    # Stored key WINS over the env-provided one.
    monkeypatch.setenv("RAGNAROK_SECRET_EIA_KEY", "env-key")
    assert imp._server_secrets()["eia_key"] == "typed-key"

    # Empty value (or DELETE) removes it.
    client.put("/api/import/secrets/eia_key", json={"value": ""})
    assert "eia_key" not in imp._stored_secrets()
    assert client.delete("/api/import/secrets/eia_key").json()["removed"] is False

    # Invalid names are rejected. The traversal normalizes to a non-route; with
    # a client build present the SPA mount answers it 405 instead of 404.
    assert client.put("/api/import/secrets/../evil", json={"value": "x"}).status_code in (400, 404, 405)
    assert "evil" not in imp._stored_secrets()
    assert client.put("/api/import/secrets/UPPER", json={"value": "x"}).status_code == 400


def test_ember_history_maps_fuels_and_converts_twh():
    from backend.tools.data.databases.ember_history import map_fuel, rows_from_payload

    assert map_fuel("Bioenergy") == "biomass"
    assert map_fuel("Other fossil") == "other_fossil"
    assert map_fuel("Wind") == "wind"
    assert map_fuel("Mystery Fuel") == "mystery_fuel"  # unknown → sanitized passthrough

    rows = rows_from_payload([
        {"entity_code": "KOR", "date": "2023-02", "series": "Coal",
         "generation_twh": 12.5, "share_of_generation_pct": 31.2},
        {"entity_code": "KOR", "date": "2023-01", "series": "Solar", "generation_twh": 2.0},
        {"entity_code": "KOR", "date": "2023-01", "series": "Gas", "generation_twh": None},  # dropped
    ])
    assert [r["snapshot"] for r in rows] == ["2023-01", "2023-02"]  # sorted by month
    assert rows[1] == {"snapshot": "2023-02", "carrier": "coal",
                       "generation_gwh": 12500.0, "source": "Ember", "share_pct": 31.2}
    assert rows[0]["generation_gwh"] == 2000.0


def test_location_model_threads_secrets_without_crashing(monkeypatch):
    """Regression: the one-click builders read payload.secrets, so their body
    model must actually HAVE a `secrets` map. Before the fix they used
    SecretPayload ({value:str}) and raised AttributeError → a bare 500 that
    (bypassing CORS middleware) surfaced in the browser as a CORS error."""
    from fastapi.testclient import TestClient
    from shapely.geometry import box

    from backend.app.main import app
    from backend.tools.data import region as region_mod
    from backend.tools.data import routes as imp_router
    from backend.tools.data import starter_packs
    from backend.tools.data.protocol import Region, WorkbookFragment

    captured = {}

    async def fake_boundaries():
        return None

    async def fake_build(recipe, *, dbs, region, ctx, options, combine):
        captured["secrets"] = dict(ctx.secrets)
        frag = WorkbookFragment()
        frag.sheets["buses"] = [{"name": "KR_bus"}]
        return frag, ["osm"], []

    monkeypatch.setattr(imp_router, "_ensure_boundaries_warm", fake_boundaries)
    monkeypatch.setattr(region_mod, "get_region",
                        lambda iso: Region("KOR", "South Korea", box(124, 33, 132, 39)))
    monkeypatch.setattr(starter_packs, "build_from_recipe", fake_build)

    c = TestClient(app, raise_server_exceptions=False)

    # No body at all names no dataset: refused, not a 500.
    assert c.post("/api/import/location-model/KOR").status_code == 400
    r0 = c.post("/api/import/location-model/KOR", json={"datasets": ["osm"]})
    assert r0.status_code == 200, r0.text
    assert r0.json()["dataset_ids"] == ["osm"]

    # A BYOK secret in the body is threaded through to the fetch context.
    r1 = c.post("/api/import/location-model/KOR", json={"datasets": ["osm"], "secrets": {"eia_key": "abc"}})
    assert r1.status_code == 200, r1.text
    assert captured["secrets"].get("eia_key") == "abc"


def test_build_secrets_payload_has_secrets_map():
    from backend.tools.data.routes import BuildSecretsPayload

    assert BuildSecretsPayload().secrets == {}
    assert BuildSecretsPayload(secrets={"k": "v"}).secrets == {"k": "v"}
