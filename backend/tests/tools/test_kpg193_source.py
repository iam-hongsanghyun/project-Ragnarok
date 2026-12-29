"""KPG193 and KPG193 BPESD11 are read at fixed commits, with the meaning of each edition (no network).

``fixtures/kpg193_v1_5`` holds buses 1-4 of the real v1.5 files, ``fixtures/kpg193_v2_0_0_2025`` and
``fixtures/kpg193_v2_0_2030`` a few buses of the real files of 2025 and 2030, with "name in Korean" where the source has
Hangul and the generator and line ids counted anew. Another year is answered with the files of these.
"""
from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.app.session.payloads import RunPayload
from backend.app.upstream.http import AsyncClientWrapper, UpstreamNotFound
from backend.paths import BACKEND_DIR
from backend.run.engine.network import build_network, validate_model
from backend.tools.data import health
from backend.tools.data.context import ImportContext
from backend.tools.data.databases.kpg193 import family
from backend.tools.data.protocol import ConvertOptions
from backend.tools.data.registry import available_sources, get_database
from backend.tools.data.starter_packs import load_recipe

FIXTURES = BACKEND_DIR / "tests" / "fixtures"
RAW = "https://raw.githubusercontent.com/agm-center/"
REGION = SimpleNamespace(country_iso="KOR", country_name="South Korea")
ONE_DAY = {"profile_start": "2024-01-01", "profile_days": 1}
V1_5 = {"version": "v1_5"}
DATASETS = {
    "network": "network",
    "capacity": "renewable_capacity",
    "demand": "demand_profile",
    "renewables": "renewable_profile",
}
HANGUL = "\ucca0\uc6d0"


class Source:
    """The two repositories at their pinned commits as an httpx transport; every other address answers 404.

    Every day of the year has the profile of day 1 in the later editions.
    """

    def __init__(self, missing: str = "", status: int = 404, change: tuple[str, str, str] = ("", "", "")) -> None:
        self.missing, self.status = missing, status
        self.change = change  # (part of the path, text, other text)
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.asked.append(url)
        if self.missing and self.missing in url:
            return httpx.Response(self.status)
        for repo, commit, folder, sample in (
            ("kpg-193", family.V1_5.commit, "kpg193_v1_5", ""),
            ("kpg-193", family.V2_YEARS[0].commit, "kpg193_v2_0_0_", "2025"),
            ("kpg-193-bpesd11", family.BPESD11_YEARS[0].commit, "kpg193_v2_0_", "2030"),
        ):
            found = re.fullmatch(re.escape(f"{RAW}{repo}/{commit}/{folder}") + (r"(\d{4})/(.*)" if sample else "()/(.*)"), url)
            if not found:
                continue
            path = found[2]
            if sample:
                path = re.sub(r"(demand|renewables)_\d+\.csv$", r"\1_1.csv", path.replace(found[1], sample))
            file = FIXTURES / f"{folder}{sample}" / path
            if file.is_file():
                text = file.read_text(encoding="utf-8").replace("name in Korean", HANGUL)
                part, old, new = self.change
                if part and part in path:
                    assert old in text
                    text = text.replace(old, new, 1)
                return httpx.Response(200, content=text.encode("utf-8"))
        return httpx.Response(404)


#: What each dataset asks for besides its edition.
STATED: dict[str, dict[str, Any]] = {
    "network": {"cost_factor": 1, "committable": True},
    "capacity": {"storage_losses": "pump"},
    "demand": {"profile_start": "2024-01-01", "profile_days": 1},
    "renewables": {"profile_start": "2024-01-01", "profile_days": 1},
}


def _run(source: Source, dataset: str, prefix: str = "kpg193", **filters: Any) -> tuple[Any, Any]:
    filters = {**STATED[dataset], **filters}

    async def go() -> Any:
        http = AsyncClientWrapper()
        await http.aclose()
        http._client = httpx.AsyncClient(transport=httpx.MockTransport(source))
        try:
            return await db.fetch(REGION, filters, ImportContext(http=http))
        finally:
            await http.aclose()

    db = get_database(f"{prefix}_{DATASETS[dataset]}")
    result = asyncio.run(go())
    return db.to_sheets(result, ConvertOptions()), db.preview(result)


def _fetch(source: Source, dataset: str, prefix: str = "kpg193", **filters: Any) -> dict[str, list[dict[str, Any]]]:
    return _run(source, dataset, prefix, **filters)[0].sheets


def test_the_sample_gives_the_four_datasets() -> None:
    source = Source()
    network = _fetch(source, "network", **V1_5)
    assert [b["name"] for b in network["buses"]] == ["1", "2", "3", "4"]
    assert len(network["generators"]) == 4
    assert len(network["loads"]) == 4
    # A load consumes, and a generator is free: the case's operating point is no limit.
    assert not any("sign" in load for load in network["loads"])
    fleet = network["generators"] + _fetch(source, "capacity", **V1_5)["generators"]
    assert not any(k in g for g in fleet for k in ("p_set", "q_set", "p_nom_min"))
    gas = network["generators"][0]
    assert (gas["start_up_cost"], gas["shut_down_cost"]) == (pytest.approx(47398.56), 0)  # $ per start / stop
    assert gas["marginal_cost"] == pytest.approx(50.24290385)
    assert not any("capital_cost" in g for g in network["generators"] + _fetch(source, "capacity", **V1_5)["generators"])
    solar = {g["name"]: g["p_nom"] for g in _fetch(source, "capacity", **V1_5)["generators"] if g["carrier"] == "solar"}
    assert solar["gen_solar_1"] == pytest.approx(187.406)
    demand = _fetch(source, "demand", **ONE_DAY, **V1_5)["loads-p_set"]
    assert len(demand) == 24
    assert demand[0]["load_1"] == pytest.approx(62.588967343)
    assert len(_fetch(source, "renewables", **ONE_DAY, **V1_5)["generators-p_max_pu"]) == 24
    assert all(family.V1_5.commit in url for url in source.asked)  # nothing is listed


@pytest.mark.parametrize(("dataset", "path"), [
    ("network", "network/m/KPG193_ver1_5.m"),
    ("network", "network/location/bus_location.csv"),
    ("capacity", "renewables_capacity/hydro_generators_2022.csv"),
    ("renewables", "renewables_capacity/wind_generators_2022.csv"),
    ("demand", "profile/demand/daily_demand_1.csv"),
    ("renewables", "profile/renewables/renewables_1.csv"),
])
def test_a_missing_file_is_named(dataset: str, path: str) -> None:
    with pytest.raises(UpstreamNotFound, match=f"KPG193: kpg193_v1_5/{path} was not found in github.com/agm-center/kpg-193"):
        _fetch(Source(missing=path), dataset, **ONE_DAY, **V1_5)


def test_a_missing_day_ends_the_import() -> None:
    # The sample has day 1 only.
    with pytest.raises(UpstreamNotFound, match=r"daily_demand_2.csv"):
        _fetch(Source(), "demand", profile_start="2024-01-01", profile_days=2, **V1_5)


def test_another_failure_is_not_called_missing() -> None:
    with pytest.raises(RuntimeError, match="HTTP 403") as err:
        _fetch(Source(missing="hydro_generators", status=403), "capacity", **V1_5)
    assert not isinstance(err.value, UpstreamNotFound)


def test_a_load_that_feeds_in_does_not_stop_the_run() -> None:
    # KPG193 states demand net of local generation, and reactive power has either sign.
    model = _fetch(Source(), "network", **V1_5)
    model["snapshots"] = [{"snapshot": "2024-01-01 00:00"}]
    model["loads"][0]["p_set"] = -176.4
    model["generators"][0]["q_set"] = -12.5
    report = validate_model(RunPayload(model=model, scenario={}, options={}))
    assert report["errors"] == []
    assert any("negative 'p_set'" in w for w in report["notes"])


# ── The yearly editions ──────────────────────────────────────────────────────

YEARLY = [("kpg193", {"version": "v2_0_0_2025"}), ("kpg193_bpesd11", {"year": "2030"})]


@pytest.mark.parametrize(("prefix", "edition"), YEARLY)
def test_names_match_across_the_four_datasets(prefix: str, edition: dict[str, str]) -> None:
    got = {d: _fetch(Source(), d, prefix, profile_days=1, **edition) for d in DATASETS}
    network, capacity = got["network"], got["capacity"]
    buses = {b["name"] for b in network["buses"]}
    assert {r["bus"] for r in (*network["loads"], *network["generators"], *capacity["generators"], *capacity["storage_units"])} <= buses
    assert set(got["demand"]["loads-p_set"][0]) - {"snapshot"} == {r["name"] for r in network["loads"]}
    assert set(got["renewables"]["generators-p_max_pu"][0]) - {"snapshot"} == {r["name"] for r in capacity["generators"]}


@pytest.mark.parametrize(("prefix", "edition"), YEARLY)
def test_the_static_load_is_the_demand_of_the_hour_not_the_net_load(prefix: str, edition: dict[str, str]) -> None:
    change = (".m", "mpc.bus = [\n\t1\t1\t", "mpc.bus = [\n\t1\t1\t-999")  # a net load of the case
    fragment, preview = _run(Source(change=change), "network", prefix, **edition)
    first = _fetch(Source(), "demand", prefix, profile_days=1, **edition)["loads-p_set"][0]
    assert {r["name"]: r["p_set"] for r in fragment.sheets["loads"]} == {k: v for k, v in first.items() if k != "snapshot"}
    assert not any("sign" in r for r in fragment.sheets["loads"])  # PyPSA's default: a load consumes
    notes = " ".join(preview.notes)
    assert "net loads" in notes
    assert "not imported: daily generation limits" in notes


def test_status_is_commitment_for_units_and_service_for_circuits() -> None:
    network = _fetch(Source(), "network", version="v2_0_0_2025")
    # All three units have status 0 in the case: they do not run in its hour, but they have capacity.
    assert [(g["name"], g["p_nom"]) for g in network["generators"]] == [("gen_1", 725), ("gen_2", 725), ("gen_3", 874.2)]
    assert not any(k in g for g in network["generators"] for k in ("p_max_pu", "control"))  # the source states none
    assert not any(k in g for g in network["generators"] for k in ("p_set", "q_set", "p_nom_min"))
    assert network["generators"][0]["start_up_cost"] == pytest.approx(52790.06481)
    pairs = [(r["bus0"], r["bus1"]) for r in network["lines"]]
    assert (pairs.count(("1", "2")), pairs.count(("1", "3"))) == (2, 2)  # each circuit is a row
    assert network["lines"][0]["length"] == pytest.approx(25.044951)
    assert len(network["links"]) == 2

    out = _fetch(Source(change=(".m", "\t0\t0\t1\t-30", "\t0\t0\t0\t-30")), "network", version="v2_0_0_2025")
    assert [r["name"] for r in out["lines"]] == [r["name"] for r in network["lines"]][1:]
    out = _fetch(Source(change=(".m", "\t51\t53\t1\t", "\t51\t53\t0\t")), "network", version="v2_0_0_2025")
    assert [r["name"] for r in out["links"]] == ["dcline_2"]


def test_a_retired_unit_is_left_out_and_the_fuel_comes_from_the_table() -> None:
    network = _fetch(Source(), "network", "kpg193_bpesd11", year=2030)
    assert [(g["name"], g["carrier"]) for g in network["generators"]] == [("gen_1", "LNG"), ("gen_2", "LNG"), ("gen_3", "LNG")]
    assert not any("length" in r for r in network["lines"])  # the source has no lengths
    with pytest.raises(ValueError, match="gen_1 of the case is another unit"):
        _fetch(Source(change=("generator_metadata", ",12,1,3,", ",12,1,5,")), "network", "kpg193_bpesd11", year=2030)


@pytest.mark.parametrize(("prefix", "edition"), YEARLY)
def test_pumped_storage_is_a_storage_unit_and_hydro_a_generator(prefix: str, edition: dict[str, str]) -> None:
    fragment, preview = _run(Source(), "capacity", prefix, **edition)
    units = fragment.sheets["storage_units"]
    assert [u["name"] for u in units] == ["psh_1", "psh_2"]
    unit = units[0]
    assert (unit["bus"], unit["p_nom"], unit["p_min_pu"], unit["efficiency_store"], unit["efficiency_dispatch"]) == ("5", 200, -1, 0.723, 1)
    assert sum(u["p_nom"] * u["max_hours"] for u in units) == pytest.approx(2511.3)  # the group's energy
    hydro = {g["name"]: g["p_nom"] for g in fragment.sheets["generators"] if g["carrier"] == "hydro"}
    assert hydro == {"gen_hydro_5": pytest.approx(140.6)}  # without the 400 MW of pumped storage
    ratios = _fetch(Source(), "renewables", prefix, profile_days=1, **edition)["generators-p_max_pu"]
    assert not any(k.startswith("psh") for k in ratios[0])
    assert ("offshore ratio" in " ".join(preview.notes)) is (prefix == "kpg193_bpesd11")


def test_pump_power_above_turbine_power() -> None:
    change = ("hydropower_unit", "200,60,200,200,0.723", "200,60,240,240,0.723")
    units = _fetch(Source(change=change), "capacity", version="v2_0_0_2025")["storage_units"]
    assert units[0]["p_min_pu"] == pytest.approx(-1.2)
    model = _fetch(Source(), "network", version="v2_0_0_2025") | {"storage_units": units, "snapshots": [{"snapshot": "2025-01-01 00:00"}]}
    report = validate_model(RunPayload(model=model, scenario={}, options={}))
    assert (report["errors"], [w for w in report["warnings"] if "p_min_pu" in w]) == ([], [])


@pytest.mark.parametrize(("prefix", "edition"), YEARLY)
def test_an_edition_solves_as_it_comes(prefix: str, edition: dict[str, str]) -> None:
    """The sheets go through the app's network builder, and supply meets the load at every hour."""
    model: dict[str, Any] = {}
    for dataset in DATASETS:
        for sheet, rows in _fetch(Source(), dataset, prefix, profile_days=1, **edition).items():
            model.setdefault(sheet, []).extend(rows)
    model["snapshots"] = [{"snapshot": r["snapshot"]} for r in model["loads-p_set"]]
    # The sample cuts buses 51 and 53 (and another) off from the plants.
    joined = {r[k] for r in model["lines"] for k in ("bus0", "bus1")}
    cut_off = {r["name"] for r in model["loads"] if r["bus"] not in joined}
    model["loads-p_set"] = [{k: 0.0 if k in cut_off else v for k, v in r.items()} for r in model["loads-p_set"]]
    network, _ = build_network(model, {"discountRate": 0.05, "carbonPrice": 0.0}, {"forceLp": True, "enableLoadShedding": False})
    assert network.optimize(solver_name="highs", linearized_unit_commitment=True)[1] == "optimal"
    demand = network.get_switchable_as_dense("Load", "p_set").sum(axis=1)
    supply = network.generators_t.p.sum(axis=1) + network.storage_units_t.p.sum(axis=1)
    assert demand.min() > 0
    assert supply.to_numpy() == pytest.approx(demand.to_numpy())


def test_the_hours_carry_the_year_of_the_dataset() -> None:
    leap = {"version": "v2_0_0_2024", "profile_start": "2024-02-28", "profile_days": 3}
    source = Source()
    fragment, _ = _run(source, "demand", **leap)
    assert len(fragment.snapshots) == 72
    assert "2024-02-29T00:00:00" in fragment.snapshots
    assert [re.search(r"demand_(\d+)\.csv", u)[1] for u in source.asked] == ["59", "60", "61"]
    assert fragment.snapshots[-1] == "2024-03-01T23:00:00"

    # Month and day count; the year is the dataset's.
    fragment, _ = _run(Source(), "renewables", version="v2_0_0_2022", profile_start="2025-12-31", profile_days=9)
    assert (fragment.snapshots[0], len(fragment.snapshots)) == ("2022-12-31T00:00:00", 24)
    fragment, _ = _run(Source(), "demand", "kpg193_bpesd11", year=2036, profile_start="2024-12-31", profile_days=1)
    assert fragment.snapshots[-1] == "2036-12-31T23:00:00"
    with pytest.raises(ValueError, match="2025 has no 29 February"):
        _run(Source(), "demand", version="v2_0_0_2025", profile_start="2024-02-29")
    assert [e.days for e in family.V2_YEARS] == [365, 365, 366, 365]


def test_the_choices_of_the_two_sources() -> None:
    sources = {s["source_id"]: s for s in available_sources()}
    filters = {f["id"]: f for f in sources["kpg193"]["common_filters"]}
    assert [o["value"] for o in filters["version"]["options"]] == ["latest", "v2_0_0_2025", "v2_0_0_2024", "v2_0_0_2023", "v2_0_0_2022", "v1_5"]
    bpesd11 = sources["kpg193_bpesd11"]
    assert bpesd11["source_label"] == "KPG193 BPESD11"
    assert [d["short_name"] for d in bpesd11["datasets"]] == [d["short_name"] for d in sources["kpg193"]["datasets"]]
    assert [o["value"] for o in bpesd11["common_filters"][0]["options"]] == [str(y) for y in range(2024, 2039)]
    assert family.KPG193.resolve({"version": "latest"}) is family.V2_YEARS[-1]
    assert family.KPG193.resolve({"version": "kpg193_v1_5", "renewable_year": "2022"}) is family.V1_5
    assert family.BPESD11.resolve({"year": 2024}).calendar_year == 2024
    for source, said in ((family.KPG193, "Dataset version and year"), (family.BPESD11, "not given")):
        with pytest.raises(ValueError, match=said):
            source.resolve({})
    with pytest.raises(RuntimeError, match="Available: v2_0_0_2025"):
        family.KPG193.resolve({"version": "v3"})
    with pytest.raises(RuntimeError, match="renewable year"):
        family.KPG193.resolve({"version": "v2_0_0_2025", "renewable_year": "2022"})


@pytest.mark.parametrize(("dataset", "said"), [
    ("network", "Currency factor"), ("capacity", "Pumped-storage losses"), ("demand", "Profile start.*Profile length"), ("renewables", "Profile start.*Profile length")])
def test_a_missing_setting_is_refused_by_name(monkeypatch: pytest.MonkeyPatch, dataset: str, said: str) -> None:
    monkeypatch.setitem(STATED, dataset, {})
    with pytest.raises(ValueError, match=f"not given: {said}.*Enter it in Data import"):
        _fetch(Source(), dataset, version="v2_0_0_2025")


def test_the_starter_pack_stays_on_v1_5() -> None:
    recipe = load_recipe("KOR", 2023)
    assert recipe is not None
    assert [s["filters"]["version"] for s in recipe["steps"]] == ["v1_5"] * 4


@pytest.mark.parametrize(("prefix", "edition"), [("kpg193", V1_5), *YEARLY])
def test_no_korean_text_is_imported(prefix: str, edition: dict[str, str]) -> None:
    for dataset in DATASETS:
        fragment, preview = _run(Source(), dataset, prefix, profile_days=1, **edition)
        text = json.dumps([fragment.sheets, preview.to_json()], ensure_ascii=False)
        assert not re.search("[\uac00-\ud7a3]", text)
        if dataset == "network":
            assert fragment.sheets["buses"][0]["kpg193_name_en"] == "Cheorwon"
            assert "kpg193_name_kr" not in fragment.sheets["buses"][0]


@pytest.mark.parametrize(("prefix", "edition", "dataset", "path"), [
    ("kpg193", {"version": "v2_0_0_2023"}, "network", "kpg193_v2_0_0_2023/network/m/kpg193_v2_0_0_2023.m"),
    ("kpg193", {"version": "v2_0_0_2025"}, "capacity", "kpg193_v2_0_0_2025/renewables_capacity/hydropower_generators_2025.csv"),
    ("kpg193_bpesd11", {"year": "2038"}, "network", "kpg193_v2_0_2038/network/metadata/generator_metadata/generator_metadata_2038.csv"),
    ("kpg193_bpesd11", {"year": "2024"}, "demand", "kpg193_v2_0_2024/profile/demand/demand_1.csv"),
])
def test_a_missing_file_of_a_year_is_named(prefix: str, edition: dict[str, str], dataset: str, path: str) -> None:
    repo = "kpg-193" if prefix == "kpg193" else "kpg-193-bpesd11"
    with pytest.raises(UpstreamNotFound, match=f"{path} was not found in github.com/agm-center/{repo} at"):
        _fetch(Source(missing=path), dataset, prefix, profile_days=1, **edition)


# ── Source health ────────────────────────────────────────────────────────────


def _health(monkeypatch: pytest.MonkeyPatch, source: Source, source_id: str = "kpg193") -> dict[str, Any]:
    real = httpx.AsyncClient
    monkeypatch.setattr(health.httpx, "AsyncClient", lambda **_kw: real(transport=httpx.MockTransport(source)))
    return asyncio.run(health.check_sources([source_id]))[source_id]


@pytest.mark.parametrize("described", [family.KPG193, family.BPESD11])
def test_the_health_check_asks_for_the_files_the_importers_read(monkeypatch: pytest.MonkeyPatch, described: family.Source) -> None:
    source = Source()
    for edition in described.checked:
        for dataset in DATASETS:
            _fetch(source, dataset, described.id_prefix, profile_days=1, **{described.edition_filter.id: edition.choice})
    assert set(described.required_file_urls()) == set(source.asked)
    assert _health(monkeypatch, source, described.source_id)["ok"] is True


def test_the_health_check_names_a_missing_file(monkeypatch: pytest.MonkeyPatch) -> None:
    out = _health(monkeypatch, Source(missing="bus_location.csv"))
    assert (out["ok"], out["status"]) == (False, 404)
    assert "bus_location.csv" in out["error"]


def test_a_probe_address_that_is_gone_is_not_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "HEALTH_PROBES", {"kpg193": "https://example.org/gone"})
    monkeypatch.setattr(health, "REQUIRED_FILES", {})
    assert _health(monkeypatch, Source())["ok"] is False
