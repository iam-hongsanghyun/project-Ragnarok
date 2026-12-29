"""The two-region example with every real part: clock, power pack, PyPSA dispatch, project finance and ledger; nothing stands in.

The first year is compared with the hand answers of ``docs/market-exchange/two_regions.json``. Skipped without the power pack.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from backend.app.exchange import ExchangeError, Part, Row, Tables
from backend.app.project_settings import mago_gate
from backend.market.structure.stages.market_clock import pack
from backend.market.structure.stages.market_clock.inputs import check_inputs
from backend.market.structure.stages.market_clock.parts import resolve
from backend.market.structure.stages.market_clock.runner import Done, Simulation
from backend.market.structure.stages.market_clock.store import RunStore
from backend.tests._market_example import EXAMPLE, sheets

_installed, _install_reason = mago_gate.mago_installed()
if not _installed:
    pytest.skip(str(_install_reason), allow_module_level=True)


@pytest.fixture(autouse=True)
def _enable_mago(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_ENABLE_MAGO", "1")

LAST = 2032  # wind takes two years, so it runs in the last one
#: With every other plant out, the 50 MW of wind are all there is: 45 % of them in N, or 40 % in S.
WIND = {"wind_n": 22.5, "wind_s": 20.0}


def _only(wind: float, hours: int) -> dict[str, float]:
    """The largest shortage of each region when all have to live on ``wind``, which the line can bring to either side.

    The use of a year is spread over its hours, so a leap year has less power. Whoever is not first in line gets the wind, and N is first with the
    share of its load; so N lacks its load less (1 - share) x wind, and S its load less share x wind, each in its own worst block.
    """
    north, blocks = 100 * 8760 / hours, [s * 8760 / hours for s in (160, 210)]
    return {"N": max(north - s / (north + s) * wind for s in blocks), "S": max(s - north / (north + s) * wind for s in blocks)}


def _settings(last: int) -> dict[str, object]:
    return {"fromYear": 2030, "toYear": last, "days": "all", "seriesYear": 2030, "seed": 7, "actors": "mago"}


def _net(done: Done) -> dict[str, float]:
    net: Counter[str] = Counter()
    for r in done.results["ledger"]:
        net[r["receiver"]] += r["amount"]
        net[r["payer"]] -= r["amount"]
    return dict(net)


def _go(name: str, tables: Tables, settings: dict[str, object], actors: Part | None = None) -> tuple[RunStore, list[Done]]:
    store = RunStore.create(name, tables, {"title": name, "session": "t", "settings": settings, "steps": 0})
    parts = resolve(tables, "mago")
    sim, done = Simulation(tables, settings, parts if actors is None else replace(parts, actors=actors), name, history=store.history), []
    while not sim.finished:
        before = sim.state
        done.append(sim.advance())
        store.save(done[-1], before, sim.state, 0.0)
    return store, done


@pytest.mark.parametrize("rule", ["uniform", "zonal"])
def test_three_years_with_every_real_part(rule: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    want, tables, settings = EXAMPLE["answers"][rule], sheets(rule), _settings(LAST)
    tables["RAGNAROK_SimMarket"].append({"name": "shortage_value", "value": 3000})  # so that a month without its plants has a solution
    assert check_inputs(tables, settings)["problems"] == []
    store, done = _go(rule, tables, settings)

    assert {(r["kind"], r["subject"], r["quantity"]) for r in done[0].results["decisions"]} == {("build", want["build"], 50)}
    days = [d for d in done if d.results.get("dispatch")]
    assert len(days) == 2 * 3
    for number, day in enumerate(days[:2], start=1):
        price = {(r.get("place"), str(r["snapshot"])[11:13]): r["value"] for r in day.results["prices"]}
        for block, hour in (("night", "00"), ("day", "12")):
            for bus, value in want["price"][f"day{number}"][block].items():
                assert price[(bus if rule == "zonal" else None, hour)] == pytest.approx(value)
        if f"result_day{number}" in want:
            assert {k: v for k, v in _net(day).items() if abs(v) > 1e-6} == pytest.approx({k: v for k, v in want[f"result_day{number}"].items() if v})
    assert {r["place"] for r in days[1].results["decisions"] if r["subject"] == "training"} == {want["training_site"]["day2"]}
    for step in done:
        assert sum(_net(step).values() if step.results.get("ledger") else [0]) == pytest.approx(0, abs=1e-6)

    # Only January is simulated, so from the second year every plant chooses it for its outage. PASA says so before the days come.
    months = {d.entry.start[:7]: d for d in done if d.entry.stage == "MT"}
    assert {m: {r["item"]: r["value"] for r in d.results["pasa"]} for m, d in months.items()} == {
        "2030-01": {"N": 0, "S": 0}, "2031-01": pytest.approx({"N": 100, "S": 210}), "2032-01": pytest.approx(_only(WIND[want["build"]], 8784))}
    note = next(n for n in months["2031-01"].notes if n.startswith("PASA: S is"))
    assert "210 MW short in 2031-01 (most at 2031-01-01 12:00" in note
    assert any("no operator is named" in n for n in months["2031-01"].notes)
    assert store.page("pasa", 0, 100, {"time": "2031-01", "item": "S"}, None, None)["rows"][-1]["value"] == pytest.approx(210)
    for day in days:  # what PASA found is what the days then lack
        lost = max(sum(r["actual"] for r in day.results["shortage"] if r["snapshot"] == t) for t in {r["snapshot"] for r in day.results["dispatch"]})
        assert lost == pytest.approx({2030: 0, 2031: 310, 2032: 310 * 8760 / 8784 - WIND[want["build"]]}[day.entry.year], abs=1e-4)

    ran = [{r["asset"]: r["mw"] for r in d.results["dispatch"]} for d in days]
    assert want["build"] not in ran[3] and ran[4][want["build"]] > 0  # not before 2032


def test_the_check_says_that_the_outlook_has_no_first_price() -> None:
    problems = check_inputs(sheets("uniform", RAGNAROK_SimOutlookValues=[]), _settings(2030))["problems"]
    assert any("RAGNAROK_SimOutlookValues" in p and "2029" in p for p in problems)


def test_an_operator_that_moves_outages_ends_the_shortage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    tables = sheets("zonal")
    tables["RAGNAROK_SimMarket"].append({"name": "operator", "value": "KPX"})
    tables["RAGNAROK_SimActors"].append({"actor": "KPX", "type": "operator"})
    assert any("KPX has no active rule" in n for n in check_inputs(tables, _settings(2031))["notes"])

    def actors(t: Tables, step: Row) -> Tables:
        out = pack.decide(t, step)
        if any(r["name"] == "capacity_short" for r in t["seen"]):
            out["decisions"] = [r for r in out.get("decisions", []) if r["actor"] != "KPX"] + [
                {"step": step["step"], "actor": "KPX", "kind": "outage", "subject": r["subject"], "time": r["time"], "quantity": 0, "unit": "MW", "reason": "PASA is short"}
                for r in t["decisions"] if r["kind"] == "outage"]
        return out

    _, done = _go("operator", tables, _settings(2031), actors)
    month = next(d for d in done if d.entry.start[:7] == "2031-01" and d.entry.stage == "MT")
    assert [(r["asked"], r["item"], r["value"]) for r in month.results["pasa"]] == [(1, "N", pytest.approx(100)), (1, "S", pytest.approx(210)), (2, "N", 0), (2, "S", 0)]
    assert len([n for n in month.notes if n.startswith("KPX replaced outage")]) == 3
    assert all(d.results["dispatch"] for d in done if d.entry.stage == "ST")


def test_the_operators_own_rule_postpones_the_largest_outages_where_it_is_short(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """All three plants are out: N lacks 100 and S 210 MW. Coal (300 in N) and gas1 (200 in S) cover the 310 MW, so gas2 stays out: 300 + 200 serve 310, 210 of them in S."""
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    tables = sheets("zonal")
    tables["RAGNAROK_SimMarket"].append({"name": "operator", "value": "KPX"})
    tables["RAGNAROK_SimActors"].append({"actor": "KPX", "type": "operator"})
    tables["RAGNAROK_SimRules"].append({"applies_to": "operator", "stage": "MT", "decision": "outage", "rule": "postpone_largest_outages"})
    assert not any("KPX has no active rule" in n for n in check_inputs(tables, _settings(2031))["notes"])
    _, done = _go("operator", tables, _settings(2031))
    month = next(d for d in done if d.entry.start[:7] == "2031-01" and d.entry.stage == "MT")
    assert [(r["asked"], r["item"], r["value"]) for r in month.results["pasa"]] == [(1, "N", pytest.approx(100)), (1, "S", pytest.approx(210)), (2, "N", 0), (2, "S", 0)]
    assert sorted((r["actor"], r["subject"], r["time"], r["quantity"]) for r in month.results["decisions"] if r["kind"] == "outage") == [
        ("GenA", "gas2", "2031-01", 100), ("KPX", "coal", "2031-02", 300), ("KPX", "gas1", "2031-02", 200)]


def test_a_day_that_cannot_be_served_names_what_pasa_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    with pytest.raises(ExchangeError, match=r"ST 2031-01-01.*has no solution.*PASA found for this month: N is 100 MW short in 2031-01 .*S is 210 MW short in 2031-01"):
        _go("stops", sheets("uniform"), _settings(2031))


def test_a_plant_that_is_a_link_is_dispatched_and_paid_like_the_generator_it_replaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAGNAROK_DATA_DIR", str(tmp_path))
    tables, settings = sheets("uniform"), _settings(2030) | {"actors": "table"}
    tables["buses"] += [{"name": "gas grid", "carrier": "gas"}]
    supply = {"name": "gas supply", "bus": "gas grid", "carrier": "gas", "p_nom": 1000, "marginal_cost": 40}
    tables["generators"] = [supply if g["name"] == "gas1" else g for g in tables["generators"]]
    # 400 MW of gas at 50 % are 200 MW, and gas at 40 is power at 80: gas1 of the example.
    tables["links"] = [{"name": "gas1", "bus0": "gas grid", "bus1": "S", "carrier": "gas", "owner": "GenB", "p_nom": 400, "efficiency": 0.5}]
    assert check_inputs(tables, settings)["problems"] == []
    parts = resolve(tables, "table")
    _, done = _go("link", tables, settings, parts.actors)
    want = EXAMPLE["answers"]["uniform"]["result_day1"]
    assert {k: v for k, v in _net(next(d for d in done if d.entry.stage == "ST")).items() if abs(v) > 1e-6} == pytest.approx({k: v for k, v in want.items() if v})
    del tables["links"][0]["owner"]
    assert any("links, row 1: owner is blank" in p for p in check_inputs(tables, settings)["problems"])
