r"""The operating reserve in PASA (setting ``pasaReserve``): LOLE, unserved energy, ranking and maintenance dates, each worked out by hand.

Three units, load 100 MW in every hour: ``a`` 80 MW, out 10 % of the time, ``c`` 60 MW, out 20 %, ``sure`` 60 MW, never out. The four states and
the power they leave: none out 200 MW (0.72), only a out 120 (0.08), only c out 140 (0.18), both out 60 (0.02).

ASCII: short = max(L + R - G, 0), at most L; LOLE = 8760 * P(short > 0); EUE = 8760 * E[short]
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.app.outages import maintenance
from backend.app.outages import samples as outages
from backend.market.structure.stages.chain import adequacy_loop, ranking, report, settings
from backend.results.analysis.reliability.adequacy import StorageFleet, StorageReserve, storage_dispatch
from backend.results.results.history import run_store
from backend.tests._chain_small import STAMPS, START, _work, store  # noqa: F401 - store is a fixture
from backend.tests._outage_data import with_outages
from backend.tests.app.test_chain_maintenance import _dates
from backend.tests.market.structure.test_chain_adequacy import LOOP, _units

HOURS = 10
A, C = ("generators", "a"), ("generators", "c")


def _model(hours: int = HOURS, **sheets: Any) -> dict[str, Any]:
    unit = {"bus": "b", "carrier": "gas"}
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas"}, {"name": "battery"}],
        "snapshots": [{"snapshot": t.isoformat()} for t in pd.date_range("2030-01-01", periods=hours, freq="h")],
        "loads": [{"name": "L", "bus": "b", "p_set": 100.0}],
        "generators": [{"name": "a", **unit, "p_nom": 80.0, "forced_outage_rate": 0.1, "mean_time_to_repair": 5}, {"name": "c", **unit, "p_nom": 60.0, "forced_outage_rate": 0.2, "mean_time_to_repair": 5},
                       {"name": "sure", **unit, "p_nom": 60.0, "forced_outage_rate": 0.0, "mean_time_to_repair": 5}], **sheets,
    }


def _states() -> list[dict[tuple[str, str], np.ndarray]]:
    """100 samples, each state as often as its probability in per cent."""
    out = np.ones(HOURS)
    return [{}] * 72 + [{A: out}] * 8 + [{C: out}] * 18 + [{A: out, C: out}] * 2


def _set(**values: Any) -> Any:
    return settings.to_settings(settings.clean({"pasaReserve": "on", "loleSamples": 300, **values}))


def _asks(kind: str, **values: Any) -> dict[str, Any]:
    return {"reserveConfig": {"enabled": True, "requirementType": kind, **values}}


def _system(options: dict[str, Any], model: dict[str, Any] | None = None, drawn: Any = None, **values: Any) -> adequacy_loop.System:
    return adequacy_loop.System(model or _model(), options, _set(**values), _states() if drawn is None else drawn)


def _eue(system: adequacy_loop.System) -> float:
    """MWh per year."""
    return float(np.clip(system.load - system.available, 0, None).mean() * 8760)


@pytest.mark.parametrize(("options", "need", "risk", "short"), [
    ({}, 0, 0.02, 0.02 * 40),
    (_asks("fixed", requirementMw=30), 30, 0.10, 0.08 * 10 + 0.02 * 70),
    (_asks("fraction", fraction=0.1), 10, 0.02, 0.02 * 50),
    # a, 80 MW, is the largest unit also in the states where it is out itself. With both out nothing is left for load: short 100, not 120.
    (_asks("largestUnit"), 80, 0.28, 0.08 * 60 + 0.18 * 40 + 0.02 * 100),
    (_asks("both", fraction=0.1), 90, 0.28, 0.08 * 70 + 0.18 * 50 + 0.02 * 100),
])
def test_lole_and_eue_over_every_state(options: dict[str, Any], need: float, risk: float, short: float) -> None:
    system = _system(options)
    assert system.lole()[0] == pytest.approx(8760 * risk, abs=0.01)
    assert _eue(system) == pytest.approx(8760 * short, rel=1e-9)
    about = system.share.about()
    assert (about["counted"], about["peakMw"]) == (need > 0, need) and about["note"]
    # Firm power that is missing: load and reserve less the 60 MW of the worst state.
    assert system.shortfall(0.0) == pytest.approx(40 + need, abs=1e-3)


@pytest.mark.parametrize(("options", "values"), [
    (_asks("largestUnit"), {"pasaReserve": "off"}),
    ({}, {}), ({"reserveConfig": {"enabled": False, "requirementType": "largestUnit"}}, {}), (_asks("fraction", fraction=0.0), {}),
])
def test_off_or_zero_changes_nothing(options: dict[str, Any], values: dict[str, Any]) -> None:
    battery = {"name": "s", "bus": "b", "carrier": "battery", "p_nom": 30.0, "max_hours": 4.0, "state_of_charge_initial": 60.0, "efficiency_store": 0.9}
    model = _model(24, storage_units=[battery])
    before = adequacy_loop.System(model, {}, settings.to_settings(settings.clean({"loleSamples": 300})))
    now = adequacy_loop.System(model, options, _set(**values))
    assert before.lole()[0] > 0 and now.lole() == before.lole() and now.share.about()["counted"] is False
    assert np.array_equal(now.generation, before.generation) and np.array_equal(now.available, before.available)
    assert now.shortfall(1.0) == before.shortfall(1.0)
    assets = [("generators", "a"), ("storage_units", "s")]
    assert now.credits(assets, 50.0) == before.credits(assets, 50.0)
    placed = [maintenance.make(_two_days(), s, options=options) for s in (_set(**values), settings.to_settings(settings.clean({})))]
    assert [placed[0][k] for k in ("rows", "peakBefore", "peakAfter")] == [placed[1][k] for k in ("rows", "peakBefore", "peakAfter")]


@pytest.mark.parametrize("storage", [False, True])
def test_lole_does_not_fall_when_the_reserve_is_counted(storage: bool) -> None:
    battery = {"name": "s", "bus": "b", "carrier": "battery", "p_nom": 30.0, "max_hours": 4.0, "state_of_charge_initial": 60.0}
    model = _model(24, storage_units=[battery])
    lole = [adequacy_loop.System(model, _asks("fixed", requirementMw=mw or 1, includeStorageUnits=storage, reserveDurationHours=1), _set(pasaReserve="on" if mw else "off")).lole()[0]
            for mw in (0, 10, 30, 80)]
    assert lole == sorted(lole) and lole[0] < lole[-1]


def test_a_unit_outside_the_providers_is_not_the_largest() -> None:
    assert _system(_asks("largestUnit", providerSelector="name=c|sure")).share.about()["peakMw"] == 60


def test_a_rule_that_a_run_refuses_is_refused() -> None:
    with pytest.raises(HTTPException, match="cannot count the operating reserve"):
        _system(_asks("fixed"))


# ── storage ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("sure", "config", "power"), [
    # Generation covers the load exactly; storage of 30 MW and 120 MWh. It discharges 20 MW for the 20 MW that are kept free: 6 hours.
    (100, {}, [100] * 6 + [80] * 4),
    # It holds the 20 MW from standstill, so nothing is used.
    (100, {"includeStorageUnits": True, "reserveDurationHours": 1}, [100] * 10),
    # 4 hours at a discharge efficiency of 0.5: 120 * 0.5 / 4 = 15 MW can be held, and the energy is then spoken for.
    (100, {"includeStorageUnits": True, "reserveDurationHours": 4, "eta": 0.5}, [95] * 10),
    # 20 MW of load first (6 hours), the other 10 MW hold reserve while energy is left after that hour; generation holds the rest.
    (80, {"includeStorageUnits": True, "reserveDurationHours": 1}, [90] * 5 + [80] + [60] * 4),
])
def test_storage_and_the_reserve(sure: float, config: dict[str, Any], power: list[float]) -> None:
    config = dict(config)
    battery = {"name": "s", "bus": "b", "carrier": "battery", "p_nom": 30.0, "max_hours": 4.0, "state_of_charge_initial": 120.0,
               "efficiency_dispatch": config.pop("eta", 1.0)}
    model = _model(storage_units=[battery])
    model["generators"] = [{"name": "sure", "bus": "b", "carrier": "gas", "p_nom": float(sure), "forced_outage_rate": 0.0, "mean_time_to_repair": 5}]
    system = _system(_asks("fixed", requirementMw=20, **config), model, [{}])
    assert system.available[0] == pytest.approx(power, abs=1e-9)


def test_generation_freed_by_storage_charges_other_storage() -> None:
    """80 MW of load, 20 MW of reserve, 100 then 60 MW of generation. While s holds the reserve, generation charges t with 20 MW."""
    fleet = StorageFleet(names=("s", "t"), carriers=("x", "x"), discharge_mw=np.array([[20.0, 20.0], [20.0, 20.0]]), charge_mw=np.array([0.0, 20.0]),
                         energy_mwh=np.array([20.0, 20.0]), eta_charge=np.ones(2), eta_discharge=np.ones(2), standing_loss=np.zeros(2),
                         initial_soc_mwh=np.array([20.0, 0.0]))
    generation, load, hours = np.array([[100.0, 60.0]]) - 20.0, np.array([80.0, 80.0]), np.ones(2)
    asked = np.full(2, 20.0)
    held = storage_dispatch(generation, load, hours, fleet, StorageReserve(asked, np.array([True, False]), 1.0))
    # Hour 2: s covers the 20 MW of load that generation leaves; it is then empty, generation holds the reserve and t covers for it.
    assert held == pytest.approx(np.array([[20.0, 40.0]]))
    assert storage_dispatch(generation, load, hours, fleet) == pytest.approx(np.array([[0.0, 20.0]]))


# ── ranking and maintenance ──────────────────────────────────────────────────


def test_the_ranking_counts_what_is_left(monkeypatch: pytest.MonkeyPatch) -> None:
    given = _states()[-1:] + _states()[:1]
    monkeypatch.setattr(outages, "shares_out", lambda *_, sample, **__: given[sample - 1])
    unserved, margin, _, reserve, _ = ranking.measure(_model(), _asks("fixed", requirementMw=30), _set(), 2)
    assert unserved == pytest.approx([70 * 8760, 0]) and margin == pytest.approx([-70, 70])
    assert reserve == {"counted": True, "peakMw": 30.0, "note": "PASA kept the operating reserve free, up to 30 MW."}


DAY = [("2030-01-01", "2030-01-01"), ("2030-01-02", "2030-01-02")]


def _two_days() -> dict[str, Any]:
    """24 hours from noon to noon. Day 1: load 500 MW, 300 MW of wind. Day 2: load 250 MW, no wind. One unit of 100 MW needs a day."""
    times = [t.isoformat() for t in STAMPS]
    unit = {"bus": "b", "carrier": "gas"}
    return {
        "buses": [{"name": "b"}], "carriers": [{"name": "gas"}, {"name": "wind"}], "snapshots": [{"snapshot": t} for t in times], "loads": [{"name": "L", "bus": "b", "p_set": 0.0}],
        "loads-p_set": [{"snapshot": t, "L": 500.0 if i < 12 else 250.0} for i, t in enumerate(times)],
        "generators": [{"name": "rest", **unit, "p_nom": 1000.0, "marginal_cost": 100.0}, {"name": "w", "bus": "b", "carrier": "wind", "p_nom": 300.0},
                       {"name": "A", **unit, "p_nom": 100.0, "marginal_cost": 10.0, "maintainable": True, "maintenance_duration": 24.0}],
        "generators-p_max_pu": [{"snapshot": t, "w": 1.0 if i < 12 else 0.0} for i, t in enumerate(times)],
    }


@pytest.mark.parametrize("method", ["rule", "exact"])
def test_maintenance_goes_where_room_is_left_after_the_reserve(method: str) -> None:
    """Net load is 200 and 250 MW, so the outage goes to day 1. Half of the load as reserve makes it 450 and 375: day 2."""
    options = _asks("fraction", fraction=0.5)
    off, on = (maintenance.make(_two_days(), _set(pasaReserve=v, placeMethod=method), options=options) for v in ("off", "on"))
    assert _dates(off) == {"A": [DAY[0]]} and (off["peakBefore"], off["peakAfter"]) == (250, 300) and not off["reserve"]["counted"]
    assert _dates(on) == {"A": [DAY[1]]} and (on["peakBefore"], on["peakAfter"]) == (450, 475)
    assert on["reserve"]["counted"] and on["reserve"]["peakMw"] == 250


# ── in a chain ───────────────────────────────────────────────────────────────


def test_the_result_of_a_chain_says_whether_the_reserve_was_counted(store: Path) -> None:  # noqa: F811
    model = with_outages(_units(), 0.1, 10)
    model["generators"][0] |= {"maintainable": True, "maintenance_duration": 24.0}
    first = {}
    for value in ("off", "on"):
        signal, outcome = _work(store, model, chainSettings={**LOOP, "loleTarget": 400, "pasaReserve": value}, **_asks("fixed", requirementMw=20))
        assert signal == "ok", outcome
        seen, stored = report.compare(outcome["runName"], START), run_store.get_run(outcome["runName"])
        for found in (seen["adequacy"], seen["maintenance"]):
            assert found["reserve"]["counted"] is (value == "on") and found["reserve"]["peakMw"] == (20 if value == "on" else 0)
        assert sum(seen["adequacy"]["reserve"]["note"] in n for n in stored["result"]["narrative"]) == 2  # maintenance and LOLE
        assert seen["adequacy"]["met"]
        first[value] = seen["adequacy"]["passes"][0]["lole"]
    assert first["on"] > first["off"]
