"""The reference model (``docs/reference-model.md``): PyPSA alone gives the answers that are stated by hand, and the page has the numbers of the code."""
from __future__ import annotations

import pandas as pd
import pypsa
import pytest

from backend.paths import REPO_ROOT
from backend.tests import _base_model as base


def test_pypsa_gives_the_answers_by_hand() -> None:
    n = pypsa.Network()
    n.set_snapshots(pd.to_datetime(base.TIMES))
    n.snapshot_weightings.loc[:, :] = base.WEIGHT
    n.add("Bus", "grid")
    n.add("Load", "town", bus="grid", p_set=pd.Series(base.LOAD, index=n.snapshots))
    for name in base.SIZE:
        n.add("Carrier", name, co2_emissions=base.CO2[name])
        n.add("Generator", name, bus="grid", carrier=name, p_nom=base.SIZE[name], marginal_cost=base.COST[name], efficiency=base.EFFICIENCY[name])
    assert n.optimize(solver_name="highs")[0] == "ok"
    assert n.objective == pytest.approx(base.TOTAL)
    assert (n.generators_t.p.sum() * base.WEIGHT).to_dict() == pytest.approx(base.ENERGY)
    assert n.buses_t.marginal_price["grid"].tolist() == pytest.approx(base.PRICE)


def test_the_hand_rule_gives_the_stated_answers() -> None:
    by_unit, cost = base.dispatch(base.units())
    assert cost == base.TOTAL
    assert {k: base.WEIGHT * sum(v) for k, v in by_unit.items()} == base.ENERGY
    assert base.TONNES == pytest.approx({"coal": 585, "gas": 80, "oil": 12})


def test_a_change_leaves_the_base_as_it_is() -> None:
    more = base.changed("generators", "gas", p_nom=70)
    new = base.changed("generators", "wind", bus="grid", p_nom=30)
    assert [g["p_nom"] for g in more["generators"]] == [100, 70, 40]
    assert [g["name"] for g in new["generators"]] == ["coal", "gas", "oil", "wind"]
    assert [g["p_nom"] for g in base.SHEETS["generators"]] == [100, 60, 40]


def test_the_page_has_the_numbers_of_the_model() -> None:
    page = (REPO_ROOT / "docs/reference-model.md").read_text(encoding="utf-8")
    for name in base.SIZE:
        assert f"| `{name}` | {base.SIZE[name]:g} | {base.COST[name]:g} | {base.EFFICIENCY[name]:g} | {base.CO2[name]:g} |" in page
        assert f"| {base.ENERGY[name]:g} | 2 *" in page
    assert "| Load (MW) | " + " | ".join(f"{mw:g}" for mw in base.LOAD) + " |" in page
    assert "| price (currency/MWh) | " + " | ".join(f"{p:g}" for p in base.PRICE) + " |" in page
    assert f"| Cost | {base.TOTAL:,.0f} |" in page and f"| CO2 | {sum(base.TONNES.values()):g} t |" in page
