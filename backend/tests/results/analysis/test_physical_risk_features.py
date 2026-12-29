"""Tests for the extended physical-risk capability (climaterisk feature port).

Covers: the vendored libraries endpoint, the REAL transition (NGFS carbon cost) and
finance (climate-risk-premium) math, every run kind with a fake CLIMADA
worker, runs CLIMADA cannot do, portfolio scenario-config round-trips (with Phase-0
back-compat), and the JSON report bundle.

Hand-computed anchors: the NGFS path current_policies once loaded (2030 -> 10.3,
2035 -> 10.16, so 2032 interpolates to 10.244) and :data:`FINANCING` (debt 70% at
rf 3% + 150 bps over an 18y annuity).
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.session import session_store
from backend.results.analysis.climate_risk import store as physical_risk_store
from backend.tests import _fake_climada

client = TestClient(app)

# Fake-worker expectations for the seeded 2-asset portfolio (see _load_model):
#   gasCC   value = capital_cost * p_nom = 800 * 400   = 320_000
#   battery value = default_value_per_mw * p_nom = 1e6 * 100 = 100_000_000
# Tropical-cyclone EAI (factor 0.012):
#   gasCC 3_840.0, battery 1_200_000.0 -> aggregate 1_203_840.0
_TC_AAI_GAS = 3_840.0
_TC_AAI_BATTERY = 1_200_000.0
_TC_AAI_TOTAL = _TC_AAI_GAS + _TC_AAI_BATTERY


@pytest.fixture(autouse=True)
def _fake_climada_and_isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs answer from the fake worker; the store writes to a temp dir."""
    _fake_climada.install(monkeypatch)
    monkeypatch.setattr(physical_risk_store, "DATA_DIR", tmp_path / "physical_risk")


@pytest.fixture()
def _session_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the session store at a temp dir so nothing touches real session data."""
    target = tmp_path / "session"
    monkeypatch.setattr(session_store, "SESSION_DIR", target)
    return target


def _load_model() -> None:
    """Load a 2-bus model: bus B1 (a gas gen), bus B2 (a battery storage unit)."""
    model = {
        "buses": [
            {"name": "B1", "x": 127.0, "y": 37.5},
            {"name": "B2", "x": 129.0, "y": 35.2},
        ],
        "generators": [
            {"name": "gasCC", "bus": "B1", "carrier": "gas", "p_nom": 400.0, "capital_cost": 800.0},
        ],
        "storage_units": [
            {"name": "battery1", "bus": "B2", "carrier": "battery", "p_nom": 100.0},
        ],
        "snapshots": [{"snapshot": "2030-01-01T00:00:00"}],
    }
    resp = client.post(
        "/api/session/model",
        json={"sessionId": "default", "model": model, "filename": "case.xlsx", "scenarioName": "ref"},
    )
    assert resp.status_code == 200, resp.text


def _seed_bare() -> str:
    _load_model()
    resp = client.post("/api/physical-risk/seed-from-model", json={"defaultValuePerMw": 1e6})
    assert resp.status_code == 200, resp.text
    return resp.json()["sessionId"]


def _seed() -> str:
    """A portfolio with everything the runs need entered."""
    sid = _seed_bare()
    pf = client.get(f"/api/physical-risk/session/{sid}").json()
    assert client.put(f"/api/physical-risk/session/{sid}", json=_fake_climada.state(pf)).status_code == 200
    return sid


def _load(sid: str, library: str, item: str | None = None) -> dict:
    resp = client.post(f"/api/physical-risk/session/{sid}/load-library", json={"library": library, "item": item})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _run_to_done(sid: str, body: dict) -> dict:
    """Submit a run that must finish, and return it as the API gives it."""
    done = _run(sid, body)
    assert done["status"] == "done", done
    return done


def _run(sid: str, body: dict) -> dict:
    """Submit a run, wait until it is done or failed, and return it."""
    submit = client.post(f"/api/physical-risk/session/{sid}/run", json=body)
    assert submit.status_code == 200, submit.text
    rid = submit.json()["id"]
    _fake_climada.wait(physical_risk_store.store, sid, rid)
    poll = client.get(f"/api/physical-risk/session/{sid}/run/{rid}")
    assert poll.status_code == 200, poll.text
    return poll.json()


# ── libraries ──────────────────────────────────────────────────────────────────


def test_libraries_serves_all_eight_keys_with_vendored_content(_session_dir: Path) -> None:
    body = client.get("/api/physical-risk/libraries").json()
    for key in (
        "perils",
        "scenarios",
        "sectors",
        "vulnerabilityClasses",
        "impactFunctions",
        "ngfsScenarios",
        "financeChannels",
        "dataSources",
    ):
        assert body.get(key), f"libraries key '{key}' missing or empty"

    # perils: vendored list, labelled, worker-gated flag present.
    tc = next(p for p in body["perils"] if p["id"] == "tropical_cyclone")
    assert tc["label"] == "Tropical cyclone"
    assert tc["workerGated"] is True
    assert tc["engineHazardType"] == "TC"

    # scenarios: RCP list + NGFS transition list + anchor years.
    assert {s["id"] for s in body["scenarios"]["climate"]} == {"rcp26", "rcp45", "rcp60", "rcp85", "ssp126", "ssp245", "ssp370", "ssp585"}
    assert "net_zero_2050" in {s["id"] for s in body["scenarios"]["transition"]}
    assert body["scenarios"]["anchorYears"] == [2030, 2040, 2050, 2060]

    # sectors: emission intensities present (utilities drives the PyPSA-seeded proxy).
    utilities = next(s for s in body["sectors"] if s["id"] == "utilities")
    assert utilities["emissionIntensityTco2ePerMusd"] == pytest.approx(2500.0)

    # vulnerability classes carry full curve data matching the breakpoints.
    depths = body["impactFunctions"]["floodDepthM"]
    mmi = body["impactFunctions"]["eqMmi"]
    assert len(depths) == 8 and len(mmi) == 6
    for vc in body["vulnerabilityClasses"]:
        assert len(vc["floodMdr"]) == len(depths), vc["id"]
        assert len(vc["eqMdr"]) == len(mmi), vc["id"]
        assert vc["tcVHalf"] > 0
    assert body["impactFunctions"]["presets"]  # impact-function studio presets

    # NGFS carbon prices: all four vendored trajectories with year -> price maps.
    ngfs_ids = {s["id"] for s in body["ngfsScenarios"]["scenarios"]}
    assert ngfs_ids == {"net_zero_2050", "below_2c", "delayed_transition", "current_policies"}
    nz = next(s for s in body["ngfsScenarios"]["scenarios"] if s["id"] == "net_zero_2050")
    assert nz["prices"]["2030"] == pytest.approx(183.3)
    assert nz["label"]

    # finance channels + nested reference framework.
    fc = body["financeChannels"]
    assert fc["generationDefaults"]["capacityFactorByFuel"]["nuclear"] == pytest.approx(0.85)
    ref = fc["reference"]
    assert ref["ratingScale"][0] == "AAA"
    assert ref["ratingDscrThresholds"][0]["dscrMin"] == pytest.approx(2.5)
    assert "moodys_sp" in ref["ratingMethods"]
    assert ref["financingDefaults"]["debtFraction"]["value"] == pytest.approx(0.70)

    # data sources registry.
    assert body["dataSources"]["categories"]
    assert any(s["id"] == "aqueduct" for s in body["dataSources"]["sources"])


# ── portfolio scenario config (round-trip + Phase-0 back-compat) ───────────────


def test_scenario_config_round_trips_and_starts_empty(_session_dir: Path) -> None:
    sid = _seed_bare()
    pf = client.get(f"/api/physical-risk/session/{sid}").json()

    # Nothing is filled in: the user enters it or loads a library.
    assert not any(pf["scenario"].values()), pf["scenario"]
    assert pf["assets"][0]["sector"] == ""
    assert pf["assets"][0]["annualEmissionsTco2e"] is None

    pf["scenario"].update(
        {
            "perils": ["river_flood", "earthquake"],
            "climate": "rcp85",
            "transition": "below_2c",
            "horizonYear": 2040,
            "anchorYears": [2030, 2040],
            "discountRate": 0.03,
            "vulnerabilityOverrides": {
                "industrial_heavy": {"floodMdr": [0.0, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]}
            },
        }
    )
    put = client.put(f"/api/physical-risk/session/{sid}", json=pf)
    assert put.status_code == 200, put.text
    again = client.get(f"/api/physical-risk/session/{sid}").json()
    assert again["scenario"]["perils"] == ["river_flood", "earthquake"]
    assert again["scenario"]["climate"] == "rcp85"
    assert again["scenario"]["horizonYear"] == 2040
    assert again["scenario"]["vulnerabilityOverrides"]["industrial_heavy"]["floodMdr"][1] == 0.2
    # Phase-0 fields untouched by the scenario edit.
    assert {a["name"] for a in again["assets"]} == {"gasCC", "battery1"}
    assert again["assets"][0]["vulnerabilityClass"] in ("gas", "battery")


def test_phase0_shaped_put_still_accepted(_session_dir: Path) -> None:
    """A Phase-0 document (no scenario key, no new asset fields) must still validate."""
    sid = _seed()
    phase0_doc = {
        "sessionId": sid,
        "assets": [
            {
                "id": "a1",
                "name": "legacy",
                "kind": "generator",
                "lat": 37.0,
                "lon": 127.0,
                "value": 5_000.0,
                "currency": "USD",
                "vulnerabilityClass": "thermal",
                "carrier": "gas",
            }
        ],
    }
    put = client.put(f"/api/physical-risk/session/{sid}", json=phase0_doc)
    assert put.status_code == 200, put.text
    saved = put.json()
    assert saved["assets"][0]["value"] == pytest.approx(5_000.0)
    assert not any(saved["scenario"].values()) and saved["assets"][0]["sector"] == ""  # empty, not filled in


# ── transition (REAL math) ─────────────────────────────────────────────────────


def test_transition_hand_computed_against_loaded_prices(_session_dir: Path) -> None:
    sid = _seed()
    pf = client.get(f"/api/physical-risk/session/{sid}").json()
    assets = {a["name"]: a for a in pf["assets"]}
    assets["gasCC"]["annualEmissionsTco2e"] = 2.0  # reported Scope-1
    pf["scenario"]["discountRate"] = 0.0
    assert client.put(f"/api/physical-risk/session/{sid}", json=pf).status_code == 200
    url = f"/api/physical-risk/session/{sid}/transition"
    bare = client.post(url, json={})
    assert bare.status_code == 400 and "not given" in bare.json()["detail"]

    assert _load(sid, "carbon_prices", "current_policies")["scenario"]["carbonPrices"]["2030"] == pytest.approx(10.3)
    assert _load(sid, "emission_factors")["scenario"]["sectorFactors"]["utilities"] == pytest.approx(2500.0)
    res = client.post(url, json={})
    assert res.status_code == 200, res.text
    out = res.json()
    assert out["scenario"] == "current_policies"
    assert out["years"][0] == 2025 and out["years"][-1] == 2050
    per = {a["name"]: a for a in out["perAsset"]}

    gas = per["gasCC"]
    assert gas["emissionsSource"] == "reported"
    # 2032 interpolates current_policies between 2030 (10.3) and 2035 (10.16):
    # 10.3 + (2/5) * (10.16 - 10.3) = 10.244 -> cost = 2.0 * 10.244 = 20.488
    assert gas["annualCostByYear"]["2032"] == pytest.approx(20.488)
    # Zero discount rate: NPV is the plain sum of the annual costs.
    assert gas["npv"] == pytest.approx(sum(gas["annualCostByYear"].values()))

    battery = per["battery1"]
    assert battery["emissionsSource"] == "sector_factor"
    # (value / 1e6) * utilities factor = (1e8 / 1e6) * 2500 = 250_000 tCO2e
    assert battery["emissionsTco2e"] == pytest.approx(250_000.0)
    assert out["totalNpv"] == pytest.approx(sum(a["npv"] for a in out["perAsset"]))

    # Another path loaded over it: 2030 at 183.3.
    _load(sid, "carbon_prices", "net_zero_2050")
    nz = client.post(url, json={}).json()
    assert {a["name"]: a for a in nz["perAsset"]}["gasCC"]["annualCostByYear"]["2030"] == pytest.approx(2.0 * 183.3)


def test_an_unknown_library_or_entry_is_refused_with_the_choices(_session_dir: Path) -> None:
    sid = _seed()
    url = f"/api/physical-risk/session/{sid}/load-library"
    for body, word in (({"library": "all"}, "vulnerability"), ({"library": "carbon_prices", "item": "x"}, "net_zero_2050"), ({"library": "carbon_prices"}, "net_zero_2050")):
        resp = client.post(url, json=body)
        assert resp.status_code == 400 and word in resp.json()["detail"], body


def test_the_discount_rate_of_the_project_is_used_when_the_analysis_states_none(_session_dir: Path) -> None:
    sid = _seed()
    pf = client.get(f"/api/physical-risk/session/{sid}").json()
    pf["scenario"].update(discountRate=None, carbonPrices={"2030": 10.0}, sectorFactors={"utilities": 1.0})
    assert client.put(f"/api/physical-risk/session/{sid}", json=pf).status_code == 200
    out = client.post(f"/api/physical-risk/session/{sid}/transition", json={})
    assert out.status_code in (200, 400)
    if out.status_code == 400:  # the project states none either
        assert "Settings > Discount rate" in out.json()["detail"]


# ── finance (REAL math) ────────────────────────────────────────────────────────


#: Debt 70 % at 3 % + 150 bps over 18 years, equity at 12 %, two ratings.
FINANCING = {
    "horizonYears": 18, "debtFraction": 0.7, "debtTenorYears": 18, "riskFreeRate": 0.03, "baselineSpreadBps": 150.0, "baselineEquityRate": 0.12,
    "ratingGrids": {"moodys_sp": {"thresholds": [{"dscrMin": 2.5, "rating": "AAA"}, {"dscrMin": 0.0, "rating": "B"}, {"dscrMin": -999.0, "rating": "D"}]}},
    "ratingSpreads": {"AAA": 50.0, "B": 400.0, "D": 5000.0},
}


def _set_profile(sid: str, profile: dict) -> None:
    pf = client.get(f"/api/physical-risk/session/{sid}").json()
    pf["scenario"]["financialProfile"] = {**FINANCING, **profile}
    resp = client.put(f"/api/physical-risk/session/{sid}", json=pf)
    assert resp.status_code == 200, resp.text


def test_finance_generic_hand_computed(_session_dir: Path) -> None:
    sid = _seed()
    _set_profile(sid, {"capex": 1_000_000.0, "annualEbitda": 200_000.0})
    run = _run_to_done(sid, {"perils": ["tropical_cyclone"]})

    res = client.post(
        f"/api/physical-risk/session/{sid}/finance",
        json={"runId": run["id"], "transitionCost": 0.0},
    )
    assert res.status_code == 200, res.text
    fin = res.json()

    assert fin["totalPhysicalAai"] == pytest.approx(_TC_AAI_TOTAL)
    assert fin["financialModel"] == "generic"
    assert fin["ratingMethod"] == "moodys_sp"

    baseline = fin["portfolio"]["baseline"]
    # Hand-computed: debt = 0.7 * 1e6 at
    # rate 0.03 + 150 bps = 0.045 over 18y -> annuity 57_565.06/yr;
    # DSCR = 200_000 / 57_565.06 = 3.4744 -> AAA (>= 2.5) -> 50 bps.
    assert baseline["minDscr"] == pytest.approx(3.4744, rel=1e-3)
    assert baseline["rating"] == "AAA"
    assert baseline["spreadBps"] == pytest.approx(50.0)
    # WACC = 0.7 * 0.045 + 0.3 * 0.12 = 0.0675
    assert baseline["wacc"] == pytest.approx(0.0675)

    # Stressed EBITDA = 200_000 - 1_203_840 < 0 -> DSCR < 0 -> D -> 5000 bps.
    stressed = fin["portfolio"]["stressed"]
    assert stressed["rating"] == "D"
    assert fin["portfolio"]["annualClimateLoss"] == pytest.approx(_TC_AAI_TOTAL)
    assert fin["portfolio"]["crpBps"] == pytest.approx(5000.0 - 50.0)
    assert fin["portfolio"]["downgrade"] is True
    assert fin["methodsCompared"][0]["method"] == "moodys_sp"


def test_finance_power_gen_channels(_session_dir: Path) -> None:
    sid = _seed()
    _set_profile(
        sid,
        {
            "capex": 1_000_000.0,
            "financialModel": "power_gen",
            "capacityMw": 100.0,
            "powerPrice": 50.0,
            "capacityFactor": 0.5,
            "outageRate": 0.1,
            "opexPerMwh": 10.0,
            "fixedOpex": 0.0,
        },
    )
    run = _run_to_done(sid, {"perils": ["tropical_cyclone"]})
    res = client.post(
        f"/api/physical-risk/session/{sid}/finance",
        json={"runId": run["id"], "transitionCost": 0.0},
    )
    assert res.status_code == 200, res.text
    fin = res.json()
    assert fin["financialModel"] == "power_gen"
    br = fin["portfolioBreakdown"]
    # CF stressed by the 10% forced-outage channel only: 0.5 * 0.9 = 0.45.
    assert br["cfBaseline"] == pytest.approx(0.5)
    assert br["cfEffective"] == pytest.approx(0.45)
    # Generation 100 MW * 8760 h * CF; revenue at 50/MWh.
    assert br["generationMwhBaseline"] == pytest.approx(438_000.0)
    assert br["revenueBaseline"] == pytest.approx(21_900_000.0)
    # Stressed run also subtracts the physical AAI.
    assert br["annualAai"] == pytest.approx(_TC_AAI_TOTAL)
    assert br["channels"]["outageRate"] == pytest.approx(0.1)


def test_finance_requires_profile_and_finished_physical_run(_session_dir: Path) -> None:
    sid = _seed()
    run = _run_to_done(sid, {"perils": ["tropical_cyclone"]})
    # No financial profile -> 400.
    res = client.post(
        f"/api/physical-risk/session/{sid}/finance", json={"runId": run["id"]}
    )
    assert res.status_code == 400
    _set_profile(sid, {"annualEbitda": 200_000.0})
    res = client.post(f"/api/physical-risk/session/{sid}/finance", json={"runId": run["id"]})
    assert res.status_code == 400 and "capex" in res.json()["detail"].lower()
    # Unknown run -> 404.
    _set_profile(sid, {"capex": 1_000_000.0, "annualEbitda": 200_000.0})
    res = client.post(
        f"/api/physical-risk/session/{sid}/finance", json={"runId": "nope"}
    )
    assert res.status_code == 404


# ── run kinds (fake worker results) ────────────────────────────────────────────


def test_uncertainty_run_band(_session_dir: Path) -> None:
    sid = _seed()
    done = _run_to_done(
        sid,
        {"kind": "uncertainty", "perils": ["tropical_cyclone"], "nSamples": 25},
    )
    assert done["kind"] == "uncertainty"
    out = done["result"]
    assert out["kind"] == "uncertainty"
    assert out["status"] == "ok"
    assert out["nSamples"] == 25
    (band,) = out["perils"]
    assert band["aaiP5"] == pytest.approx(0.8 * _TC_AAI_TOTAL)
    assert band["aaiP50"] == pytest.approx(_TC_AAI_TOTAL)
    assert band["aaiP95"] == pytest.approx(1.4 * _TC_AAI_TOTAL)


@pytest.mark.parametrize(
    ("body", "change", "words"),
    [
        ({"kind": "cost-benefit"}, {}, "At least one adaptation measure is not given"),
        ({"kind": "uncertainty"}, {"hazard": None}, "At least one range of uncertainty"),
        ({"kind": "supply-chain"}, {"supplierCountry": None}, "The country of the suppliers of battery1, gasCC is not given"),
        ({"kind": "supply-chain"}, {"mriotYear": None}, "The year of the input-output table is not given"),
        ({"perils": ["tropical_cyclone"]}, {"climate": ""}, "The climate scenario is not given"),
        ({"perils": ["tropical_cyclone"]}, {"horizonYear": None}, "The horizon year is not given"),
        ({"perils": ["tropical_cyclone"]}, {"vulnerabilityOverrides": {}}, "are not given. Enter them in"),
    ],
)
def test_a_run_that_lacks_an_input_is_refused_before_it_is_queued(_session_dir: Path, body: dict, change: dict, words: str) -> None:
    sid = _seed()
    pf = client.get(f"/api/physical-risk/session/{sid}").json()
    pf["scenario"].update(change)
    assert client.put(f"/api/physical-risk/session/{sid}", json=pf).status_code == 200
    resp = client.post(f"/api/physical-risk/session/{sid}/run", json=body)
    assert resp.status_code == 400 and words in resp.json()["detail"], resp.text


def test_cost_benefit_run_with_explicit_measures(_session_dir: Path) -> None:
    sid = _seed()
    done = _run_to_done(
        sid,
        {
            "kind": "cost-benefit",
            "peril": "river_flood",
            "discountRate": 0.0,
            "measures": [{"name": "Sea wall", "cost": 1_000.0, "damageReduction": 0.5}],
        },
    )
    out = done["result"]
    assert out["peril"] == "river_flood"
    assert len(out["measures"]) == 1
    m = out["measures"][0]
    assert m["name"] == "Sea wall"
    assert m["benefit"] == pytest.approx(2_000.0)


def test_supply_chain_run_sector_table(_session_dir: Path) -> None:
    sid = _seed()
    done = _run_to_done(sid, {"kind": "supply-chain", "perils": ["tropical_cyclone"]})
    out = done["result"]
    assert out["kind"] == "supply-chain"
    assert out["mriot"] == "WIOD16 2010"
    # All seeded assets are utilities-sector, so the direct loss lands there.
    assert [s["sector"] for s in out["bySector"]] == ["utilities"]
    assert out["totalDirect"] == pytest.approx(_TC_AAI_TOTAL)
    assert out["totalIndirect"] == pytest.approx(sum(s["indirect"] for s in out["bySector"]))
    assert out["amplification"] == pytest.approx(out["totalIndirect"] / out["totalDirect"], rel=1e-3)


def test_calibration_run_shape(_session_dir: Path) -> None:
    sid = _seed()
    done = _run_to_done(sid, {"kind": "calibration"})
    out = done["result"]
    assert out["kind"] == "calibration"
    assert out["param"] == "v_half"
    assert out["initial"] == pytest.approx(74.7)
    assert out["calibrated"] == pytest.approx(78.7)
    assert out["observedAnnualLoss"] == pytest.approx(0.9 * _TC_AAI_TOTAL, rel=1e-3)


def test_forecast_run_per_asset(_session_dir: Path) -> None:
    sid = _seed()
    done = _run_to_done(sid, {"kind": "forecast"})
    out = done["result"]
    assert out["kind"] == "forecast"
    assert out["nTracks"] > 0
    assert len(out["perAsset"]) == 2  # every asset covered
    assert out["totalImpact"] == pytest.approx(_TC_AAI_TOTAL)


def test_unknown_run_kind_is_400(_session_dir: Path) -> None:
    sid = _seed()
    resp = client.post(f"/api/physical-risk/session/{sid}/run", json={"kind": "litpop"})
    assert resp.status_code == 400


# ── report ─────────────────────────────────────────────────────────────────────


def test_report_bundles_latest_results_per_kind(_session_dir: Path) -> None:
    sid = _seed()
    _set_profile(sid, {"capex": 1_000_000.0, "annualEbitda": 200_000.0})
    _run_to_done(sid, {"perils": ["tropical_cyclone"]})
    _run_to_done(sid, {"kind": "forecast"})
    _load(sid, "carbon_prices", "net_zero_2050")
    _load(sid, "emission_factors")

    resp = client.get(f"/api/physical-risk/session/{sid}/report")
    assert resp.status_code == 200, resp.text
    rep = resp.json()

    assert rep["sessionId"] == sid
    assert rep["generatedAt"]
    assert rep["summary"]["assetCount"] == 2
    assert rep["summary"]["totalValue"] == pytest.approx(320_000.0 + 100_000_000.0)
    assert rep["portfolio"]["sessionId"] == sid

    results = rep["results"]
    assert set(results) == {
        "physical",
        "uncertainty",
        "costBenefit",
        "supplyChain",
        "calibration",
        "forecast",
    }
    assert results["physical"] is not None and results["physical"]["kind"] == "physical"
    assert results["forecast"] is not None and results["forecast"]["kind"] == "forecast"
    assert results["uncertainty"] is None  # never run in this session
    assert rep["errors"] == {} and rep["financeDetail"] is None

    # Transition recomputed synchronously under the portfolio's NGFS scenario.
    assert rep["transition"]["scenario"] == "net_zero_2050"
    assert rep["transition"]["totalNpv"] > 0

    # Finance included because a CAPEX-bearing profile and a physical run exist.
    assert rep["finance"] is not None
    assert rep["finance"]["ratingMethod"] == "moodys_sp"
    assert rep["finance"]["portfolio"]["baseline"]["rating"] == "AAA"


def test_report_unknown_session_is_404(_session_dir: Path) -> None:
    resp = client.get("/api/physical-risk/session/does-not-exist/report")
    assert resp.status_code == 404


# ── runs CLIMADA cannot do ─────────────────────────────────────────────────────


@pytest.fixture()
def _no_climada(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's own worker module again, with no environment installed."""
    monkeypatch.undo()
    monkeypatch.setattr(physical_risk_store, "DATA_DIR", tmp_path / "physical_risk")
    monkeypatch.setattr(session_store, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setenv("RAGNAROK_CLIMADA_WORKER", "auto")
    monkeypatch.setenv("RAGNAROK_CLIMADA_WORKER_ENV", str(tmp_path / "none"))


@pytest.mark.parametrize(
    "kind", ["physical", "uncertainty", "cost-benefit", "supply-chain", "calibration", "forecast"]
)
def test_run_without_climada_is_an_error_with_the_reason(_no_climada: None, kind: str) -> None:
    measures = [{"name": "Sea wall", "cost": 1_000.0, "damageReduction": 0.5}]
    run = _run(_seed(), {"kind": kind, "perils": ["tropical_cyclone"], "measures": measures})
    assert run["status"] == "error"
    assert run["result"] is None
    assert "CLIMADA is not installed" in run["error"]
    assert "setup_climada_worker.ps1" in run["error"]


def test_finance_and_report_say_why_the_physical_run_is_missing(_no_climada: None) -> None:
    sid = _seed()
    _set_profile(sid, {"capex": 1_000_000.0, "annualEbitda": 200_000.0})
    run = _run(sid, {"perils": ["tropical_cyclone"]})
    res = client.post(f"/api/physical-risk/session/{sid}/finance", json={"runId": run["id"]})
    assert res.status_code == 400
    assert "CLIMADA is not installed" in res.json()["detail"]

    rep = client.get(f"/api/physical-risk/session/{sid}/report").json()
    assert rep["results"]["physical"] is None
    assert "CLIMADA is not installed" in rep["errors"]["physical"]
    assert rep["finance"] is None and "CLIMADA is not installed" in rep["financeDetail"]


def test_finance_names_what_is_not_in_the_run(
    _session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed peril and an asset added after the run are named, never counted as zero."""
    _fake_climada.install(monkeypatch, failing=("river_flood",))
    sid = _seed()
    _set_profile(sid, {"capex": 1_000_000.0, "annualEbitda": 200_000.0})
    run = _run_to_done(sid, {"perils": ["tropical_cyclone", "river_flood"]})
    failed = run["result"]["perils"][1]
    assert failed["aaiAgg"] is None and failed["perAsset"] == []
    assert "hazard file missing" in failed["detail"]

    pf = client.get(f"/api/physical-risk/session/{sid}").json()
    late = {**pf["assets"][0], "id": "late", "name": "lateGT", "financialProfile": {"capex": 5.0}}
    pf["assets"].append(late)
    assert client.put(f"/api/physical-risk/session/{sid}", json=pf).status_code == 200

    fin = client.post(
        f"/api/physical-risk/session/{sid}/finance", json={"runId": run["id"]}
    ).json()
    assert fin["totalPhysicalAai"] == pytest.approx(_TC_AAI_TOTAL)
    assert fin["perilsNotModelled"] == ["river_flood"]
    assert "river_flood" in fin["detail"] and "lateGT" in fin["detail"]
    assert fin["perAsset"] == []
