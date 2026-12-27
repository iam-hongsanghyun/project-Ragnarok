"""Adequacy of the market simulation, against hand arithmetic on the two-region example.

N uses 100 MW and has coal (300 MW). S uses 160 MW at night and 210 MW by day and has gas1 (200) and gas2 (100). The line carries 100 MW. A block is 12 h.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from backend.app.exchange import ExchangeError, Row, Tables, check
from backend.market.structure.stages import market_pasa
from backend.tests._market_example import EXAMPLE, sheets

NIGHT, DAY = "2030-01-01 00:00", "2030-01-01 12:00"
MT = {"step": 2, "stage": "MT", "start": NIGHT, "end": "2030-01-02 12:00", "run": "t", "seed": 1}


def _tables(rules: dict[str, Any] | None = None, **more: list[Row]) -> Tables:
    out = sheets() | copy.deepcopy(EXAMPLE["state"]) | {"decisions": []} | more
    out["RAGNAROK_SimMarket"] += [{"name": k, "value": v} for k, v in (rules or {}).items()]
    return out


def _out(**mw: float) -> list[Row]:
    return [{"step": 2, "actor": "GenA", "kind": "outage", "subject": k, "time": "2030-01", "quantity": v, "unit": "MW"} for k, v in mw.items()]


def _short(tables: Tables, step: Row = MT) -> dict[str, float]:
    rows = market_pasa.run(tables, step)
    check("pasa", [{"asked": 1} | r for r in rows])
    return {r["item"]: r["value"] for r in rows}


def test_load_behind_a_line_is_short_while_the_other_side_has_power_to_spare() -> None:
    assert _short(_tables()) == {"N": 0, "S": 0}
    # S by day: 210 - gas2 100 - line 100 = 10 MW, on two days for 12 h. N has 100 MW to spare that do not fit through the line.
    n, s = market_pasa.run(_tables(decisions=_out(gas1=200)), MT)
    assert n["value"] == 0
    assert s == {"time": "2030-01", "item": "S", "value": pytest.approx(10), "mwh": pytest.approx(240), "snapshot": DAY, "limits": "ns"}


def test_a_system_that_is_short_as_a_whole_shares_it_and_names_no_line() -> None:
    # Coal out: 310 - 300 = 10 MW. Any region could be the one without; they share it by their load.
    rows = market_pasa.run(_tables(decisions=_out(coal=300)), MT)
    assert [r["value"] for r in rows] == pytest.approx([10 * 100 / 310, 10 * 210 / 310], abs=1e-6)
    assert all(r.get("limits") is None for r in rows)


def test_what_does_not_run_yet_or_any_more_does_not_count() -> None:
    assert _short(_tables(decisions=_out(gas1=190))) == {"N": 0, "S": 0}  # 10 MW of it stay: exactly enough
    for status in ("waiting", "building", "retired"):
        tables = _tables()
        tables["state_assets"][1]["status"] = status
        assert _short(tables) == {"N": 0, "S": pytest.approx(10)}
    tables = _tables(decisions=_out(gas1=200))  # a wind project of 50 MW at 40 % in S: 20 MW when it runs
    wind = {"asset": "wind_s", "component": "generators", "actor": "Entrant", "mw": 50, "project": "wind_s", "online_year": 2030}
    tables["state_assets"].append(wind | {"status": "building"})
    assert _short(tables)["S"] == pytest.approx(10)
    tables["state_assets"][-1]["status"] = "running"
    assert _short(tables)["S"] == 0
    tables["state_assets"].append({"asset": "ns", "component": "lines", "actor": "Kepco", "status": "running", "mw": 70})  # a smaller line: 210 - 120 - 70
    assert _short(tables)["S"] == pytest.approx(20)


def test_a_margin_and_a_reserve_count_only_when_they_are_stated() -> None:
    # 10 % more load: S asks 231 by day and gets 100 + 100.
    assert _short(_tables({"pasa_margin": 0.1}, decisions=_out(gas1=200)))["S"] == pytest.approx(31)
    # 300 MW without coal; load 310 at most. A reserve of 40 MW makes it 50.
    reserve = {"reserve.requirementType": "fixed", "reserve.requirementMw": 40}
    assert sum(_short(_tables(reserve, decisions=_out(coal=300))).values()) == pytest.approx(10, abs=1e-5)
    assert sum(_short(_tables(reserve | {"pasa_reserve": "yes"}, decisions=_out(coal=300))).values()) == pytest.approx(50, abs=1e-5)


def test_regions_come_from_a_column_or_a_number() -> None:
    tables = _tables({"pasa_region_column": "area"}, decisions=_out(gas1=200))
    tables["buses"] = [{"name": "N", "area": "all"}, {"name": "S", "area": "all"}]
    assert _short(tables) == {"all": 0}  # 400 MW for 310: the line inside a region is not seen
    assert _short(_tables({"pasa_regions": 1}, decisions=_out(gas1=200))) == {"S": 0}
    assert _short(_tables({"pasa_regions": 2}, decisions=_out(gas1=200))) == {"N": 0, "S": pytest.approx(10)}


def test_a_month_with_a_decided_energy_uses_that_energy() -> None:
    # city_use is 100 MW at night and 150 by day. A month of 744 h with 125 x 744 x 1.2 MWh has 20 % more: 180 by day, so 240 in S, 40 more than arrive.
    use = {"step": 2, "actor": "Homes", "kind": "monthly_demand", "subject": "city_use", "time": None, "quantity": 125 * 744 * 1.2, "unit": "MWh"}
    assert _short(_tables(decisions=[*_out(gas1=200), use]))["S"] == pytest.approx(40)


def test_storage_gives_what_it_has_and_can_take_in() -> None:
    # 10 MW short for 12 h need 120 MWh. A battery with 60 MWh (no losses) is empty half way through the block, so 5 MW stay missing on the first day.
    # At night the line has 40 MW to spare (160 - 100 - 100), so on the second day it has taken in the 60 MWh again.
    tables = _tables(decisions=_out(gas1=200), storage_units=[{"name": "battery", "bus": "S", "carrier": "battery", "p_nom": 10, "max_hours": 6}],
                     state_operation=[{"asset": "battery", "mwh": 0}])
    tables["state_assets"].append({"asset": "battery", "component": "storage_units", "actor": "GenA", "status": "running", "mw": 10})
    s = market_pasa.run(tables, MT)[1]
    assert (s["value"], s["mwh"]) == (pytest.approx(5), pytest.approx(120))
    tables["state_assets"][-1]["status"] = "retired"
    assert _short(tables)["S"] == pytest.approx(10)


def test_a_year_has_a_row_for_every_month() -> None:
    tables = _tables(decisions=_out(gas1=200))
    for name in ("snapshots", "RAGNAROK_SimShapes"):
        tables[name] += [r | {"snapshot": r["snapshot"].replace("2030-01", "2030-02")} for r in tables[name]]
    rows = market_pasa.run(tables, MT | {"step": 1, "stage": "LT", "end": "2030-02-02 12:00"})
    assert [(r["time"], r["item"], round(r["value"], 6)) for r in rows] == [("2030-01", "N", 0), ("2030-01", "S", 10), ("2030-02", "N", 0), ("2030-02", "S", 0)]


@pytest.mark.parametrize(("rules", "said"), [
    ({"pasa_margin": "much"}, r"\(pasa_margin\): value: 'much' is not a number"),
    ({"pasa_region_column": "zone"}, "buses has no values in a column zone"),
    ({"pasa_region_column": "name", "pasa_regions": 2}, "not both"),
    ({"pasa_regions": 1.5}, "not a whole number"),
    ({"pasa_reserve": "perhaps"}, "not yes or no"),
    ({"pasa_reserve": "yes"}, "the market states no reserve"),
])
def test_a_rule_that_cannot_be_used_is_named(rules: dict[str, Any], said: str) -> None:
    with pytest.raises(ExchangeError, match=said):
        market_pasa.run(_tables(rules), MT)


def test_more_regions_than_memory_can_hold_stop_with_the_way_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(market_pasa, "_free_memory", lambda: 100)
    with pytest.raises(ExchangeError, match=r"2 regions have 3 cuts.*State pasa_region_column"):
        market_pasa.run(_tables(), MT)
