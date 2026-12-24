"""Yearly pollutant limits in a whole chain over two investment periods: LT, then MT and ST of each single year (models of test_chain_periods).

``base`` and ``late`` emit 1 kg of dust per MWh of electricity, ``peak`` none. Without a limit they carry 30,000 MWh in 2030 and 60,000 MWh in
2040. The limits leave 20 t and 45 t in the 200 h of a period, so 20,000 MWh and 45,000 MWh.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from backend.market.structure.stages.chain import definition
from backend.tests.market.structure.test_chain_periods import (
    _built,
    _limited,
    _lt_binds,
    _use,
)
from backend.tests.market.structure.test_chain_run import store  # noqa: F401

PER_YEAR = 8760.0 / 200.0


def _dusty() -> dict[str, Any]:
    factors = [{"pollutant": "dust", target: name, "factor": f, "unit": "kg/MWh_electric"} for target, name, f in
               (("generator", "base", 1.0), ("generator", "late", 1.0), ("carrier", "gas", 0.0))]
    rows = [{"name": "dust", "limit": 20.0 * PER_YEAR}, {"name": "dust", "year": 2040, "limit": 45.0 * PER_YEAR, "price": 1000.0}]
    return {**_built(), "RAGNAROK_Pollutants": rows, "RAGNAROK_EmissionFactors": factors}


@pytest.mark.parametrize("with_lt", [True, False])
def test_every_year_of_a_pathway_keeps_its_own_limit(store: Path, with_lt: bool) -> None:  # noqa: F811
    model, chain = _dusty(), definition.standard()
    if not with_lt:
        chain["stages"] = [s for s in chain["stages"] if s["id"] != "lt"]
        chain["links"] = [k for k in chain["links"] if k["from"] != "lt"]
        for g in model["generators"]:
            g.update(p_nom=400.0, p_nom_extendable=False)
    years, seen = _limited(store, model, chain)
    if with_lt:
        _lt_binds(seen)
    for year, tonnes in ((2030, 20.0), (2040, 45.0)):
        run = years[year]
        dust = next(p for p in run["result"]["pollutants"]["pollutants"] if p["name"] == "dust")
        [row] = dust["limits"]
        assert (row["name"], row["limit"]) == ("dust limit 2030", pytest.approx(tonnes))  # the hours of the model are those of 2030
        assert row["used"] == pytest.approx(tonnes, rel=1e-6)
        assert (sum(_use(run, "base")) + sum(_use(run, "late"))) / 1000.0 == pytest.approx(tonnes, rel=1e-6)
        assert dust["cost"] == pytest.approx(1000.0 * tonnes if year == 2040 else 0.0)
        assert "year" not in run["model"]["RAGNAROK_Pollutants"][0]
        assert len(run["model"]["RAGNAROK_ChainPaths"]) > 1
