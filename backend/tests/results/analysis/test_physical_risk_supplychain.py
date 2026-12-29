"""The supply-chain indirect loss against hand-worked input-output tables (no CLIMADA needed)."""
from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.physical_risk_worker.supplychain import (
    compute_supplychain,
    indirect_loss,
    place_losses,
    sector_tables,
)
from backend.results.analysis.climate_risk import worker
from backend.results.analysis.climate_risk.entities import Portfolio
from backend.results.analysis.climate_risk.libraries import load_libraries

# Region KOR, two sectors. A = [[0.2, 0.3], [0.1, 0.4]]: det(I - A) = 0.8 * 0.6 - 0.3 * 0.1 = 0.45, so
# L = 1/0.45 * [[0.6, 0.3], [0.1, 0.8]]; column sums 14/9 and 22/9.
TWO = pd.MultiIndex.from_tuples([("KOR", "Steel"), ("KOR", "Power")], names=["region", "sector"])
L_TWO = pd.DataFrame(np.array([[0.6, 0.3], [0.1, 0.8]]) / 0.45, index=TWO, columns=TWO)


def test_one_sector_loss_is_the_column_sum_less_one() -> None:
    np.testing.assert_allclose(L_TWO, np.linalg.inv(np.eye(2) - [[0.2, 0.3], [0.1, 0.4]]), rtol=1e-12)
    out = indirect_loss(L_TWO, pd.Series([0.0, 90.0], index=TWO))
    # dx = 90 * [0.3, 0.8] / 0.45 = [60, 160]; less the direct 90 in Power = [60, 70].
    np.testing.assert_allclose(out, [60.0, 70.0], rtol=1e-12)
    assert out.sum() / 90.0 == pytest.approx(22 / 9 - 1, rel=1e-12)


def test_three_sector_chain() -> None:
    # Ore -> steel -> car: a car needs 0.5 steel, a steel 0.4 ore. A lost car demand of 100 loses
    # 100 cars (the direct loss), 50 steel and 20 ore.
    idx = pd.MultiIndex.from_product([["KOR"], ["Ore", "Steel", "Car"]])
    A = np.array([[0, 0.4, 0], [0, 0, 0.5], [0, 0, 0]])
    L = pd.DataFrame(np.linalg.inv(np.eye(3) - A), index=idx, columns=idx)
    np.testing.assert_allclose(indirect_loss(L, pd.Series([0, 0, 100.0], index=idx)), [20, 50, 0], atol=1e-12)


def test_one_solve_for_the_yearly_loss_equals_the_frequency_weighted_events() -> None:
    freq = np.array([0.1, 0.02, 0.5])  # per year
    events = np.array([[10.0, 0.0], [400.0, 900.0], [0.0, 3.0]])  # loss per event and sector
    each = sum(f * indirect_loss(L_TWO, pd.Series(e, index=TWO)) for f, e in zip(freq, events, strict=True))
    np.testing.assert_allclose(indirect_loss(L_TWO, pd.Series(freq @ events, index=TWO)), each, rtol=1e-12)


def test_the_table_unit_cancels() -> None:
    dy = pd.Series([2.0e6, 5.0e6], index=TWO)
    np.testing.assert_allclose(indirect_loss(L_TWO, dy / 1e6) * 1e6, indirect_loss(L_TWO, dy), rtol=1e-12)


# ── placing the losses ────────────────────────────────────────────────────────

NAMES = {"steel": ["Steel"], "utilities": ["Power"], "water": ["Water", "Sewage"], "idle": ["Idle"], "gone": ["Nowhere"]}
REGIONS = ["JPN", "KOR", "ROW"]
TABLE_SECTORS = ["Steel ", "Power", "Water", "Sewage", "Idle"]  # the stray space is in the real tables too
X = pd.Series([10.0, 20.0, 30.0, 10.0, 0.0] * 3, index=pd.MultiIndex.from_product([REGIONS, TABLE_SECTORS]))


def _place(rows: list[tuple[str, str, float, str | None]], x: pd.Series = X) -> tuple[pd.Series, list[str]]:
    assets: list[dict[str, Any]] = [{"name": n, "sector": s} for n, s, _, _ in rows]
    return place_losses(assets, [r[2] for r in rows], [r[3] for r in rows], NAMES, x, lambda c: c)


def test_each_loss_goes_to_its_own_country_and_sector() -> None:
    dy, notes = _place([("a", "steel", 5.0, "KOR"), ("b", "utilities", 7.0, "JPN"), ("c", "utilities", 1.0, "JPN")])
    assert dy[dy > 0].to_dict() == {("KOR", "Steel "): 5.0, ("JPN", "Power"): 8.0}
    assert notes == []


def test_several_table_sectors_share_a_loss_by_output() -> None:
    dy, _ = _place([("a", "water", 8.0, "KOR")])
    assert dy[dy > 0].to_dict() == {("KOR", "Water"): 6.0, ("KOR", "Sewage"): 2.0}


def test_a_country_without_its_own_region_is_named() -> None:
    dy, notes = _place([("a", "steel", 5.0, "VNM")])
    assert dy[dy > 0].to_dict() == {("ROW", "Steel "): 5.0}
    assert "VNM" in notes[0] and "rest-of-world" in notes[0]


@pytest.mark.parametrize(
    ("sector", "country", "x", "words"),
    [
        ("steel", None, X, "no supplier country"),
        ("typo", "KOR", X, "sector 'typo'"),
        ("gone", "KOR", X, "'Nowhere'"),
        ("idle", "KOR", X, "no output"),
        ("steel", "VNM", X.drop("ROW"), "country VNM"),
    ],
)
def test_an_asset_that_cannot_be_placed_is_named(sector: str, country: str | None, x: pd.Series, words: str) -> None:
    dy, notes = _place([("Plant 1", sector, 5.0, country), ("ok", "steel", 1.0, "KOR")], x)
    assert dy.sum() == 1.0
    assert len(notes) == 1 and words in notes[0] and "Plant 1" in notes[0]
    assert _place([("Plant 1", sector, 0.0, country)], x)[1] == []  # no loss, nothing to place


def test_every_portfolio_sector_is_in_every_table() -> None:
    ids = {s["id"] for s in load_libraries()["sectors"]["sectors"]}
    tables = sector_tables()
    assert set(tables) == {"WIOD16", "OECD23", "EXIOBASE3"}
    for table in tables.values():
        assert set(table) == ids and all(table.values())


# ── request and result ────────────────────────────────────────────────────────


def _request(**kw: Any) -> dict[str, Any]:
    asset = {"name": "a", "currency": "USD", "sector": "steel", "supplier_country": "KOR"}
    return {"assets": [asset, asset], "climate_scenario": "rcp45", "anchor_years": [2040], "mriot_type": "WIOD16", "mriot_year": 2010, **kw}


def test_an_unknown_table_is_refused() -> None:
    out = compute_supplychain(_request(mriot_type="EORA26"))
    assert out["status"] == "error" and "EORA26" in out["detail"] and "WIOD16" in out["detail"]


def test_no_country_of_the_suppliers_stops_with_the_names() -> None:
    out = compute_supplychain(_request(assets=[{"name": "a", "currency": "USD", "sector": "steel"}]))
    assert out["status"] == "error" and "country of the suppliers is not given for: a" in out["detail"]


def test_the_result_carries_its_unit() -> None:
    body = {
        "status": "ok", "mriot": "WIOD16 2010", "currency": "USD", "unit": "USD per year",
        "total_direct": 10.0, "direct_propagated": 8.0, "total_indirect": 4.0, "amplification": 0.5,
        "by_sector": [{"sector": "Steel", "indirect": 4.0}],
    }
    out = worker.parse_result("supply-chain", json.loads(json.dumps(body)), Portfolio(sessionId="s", currency="USD", assets=[]))
    assert (out.unit, out.directPropagated, out.amplification) == ("USD per year", 8.0, 0.5)
