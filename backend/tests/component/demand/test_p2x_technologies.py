"""The P2X technology values: what a blank value counts as, what is refused, and the annualisation identity."""
from __future__ import annotations

import pytest
from numpy.testing import assert_allclose
from pypsa.costs import annuity as annuity_factor

from backend.component.demand.p2x import technologies as tech
from backend.tests._p2x_fixtures import file_values


def test_constants_follow_the_specification() -> None:
    k = tech.constants()
    assert k["h2_lhv_kwh_per_kg"] == 33.33 and k["nh3_lhv_kwh_per_kg"] == 5.17 and k["meoh_lhv_kwh_per_kg"] == 5.54


def test_electrolyser_values_are_the_dea_2030_100mw_sheet() -> None:
    d = file_values()
    assert_allclose(d["electrolyser_aec"]["specific_energy"], 53.5658, atol=5e-5)      # kWh_el/kg_H2, stack + BOP
    assert_allclose(d["electrolyser_aec"]["capex"], 550 * 1.2573346, rtol=1e-6)         # EUR2020 550 -> EUR2025
    assert d["electrolyser_aec"]["stack_lifetime_hours"] == 92500 and d["electrolyser_pem"]["stack_lifetime_hours"] == 77500
    assert_allclose(tech.lhv_efficiency(d["electrolyser_aec"]["specific_energy"], 33.33), 0.6222, atol=5e-5)


def test_overrides_and_validation() -> None:
    eff = tech.resolve_parameters({"electrolyser_aec.capex": 600, "electrolyser_aec.fom": None})
    assert eff["electrolyser_aec"]["capex"] == 600 and eff["electrolyser_aec"]["fom"] is None
    # a blank value is neutral, or absent
    blank = eff["electrolyser_pem"]
    assert blank["specific_energy"] == 33.33 and blank["water_use"] == 0 and blank["capex"] is None and blank["lifetime"] is None
    assert eff["haber_bosch"]["h2_input"] == 1 and eff["co2_dac"]["heat_cop"] == 1
    with pytest.raises(ValueError, match=r"State PEM electrolyser: overnight cost \(electrolyser_pem.capex, currency/kW_el\)"):
        tech.need(eff, "electrolyser_pem", "capex", "it is sized")
    with pytest.raises(ValueError, match="Unknown P2X parameter"):
        tech.resolve_parameters({"electrolyser_aec.nope": 1})
    with pytest.raises(ValueError, match="number"):
        tech.resolve_parameters({"electrolyser_aec.capex": "x"})


@pytest.mark.parametrize("fom,life,rate", [(4.0, 25, 0.05), (2.0, 20, 0.07), (0.0, 30, 0.03)])
def test_overnight_equivalent_annualises_to_capex_times_annuity_plus_fom(fom, life, rate) -> None:
    k = 1.0e6
    k_eq = tech.overnight_equivalent(k, fom, life, rate)
    assert_allclose(k_eq * annuity_factor(rate, life), k * (annuity_factor(rate, life) + fom / 100), rtol=1e-12)
    a = annuity_factor(rate, life)
    assert_allclose(tech.fom_share(fom, life, rate), (fom / 100) / (a + fom / 100), rtol=1e-12)


def test_unit_conversions() -> None:
    assert_allclose(tech.kg_to_mwh(1000.0, 33.33), 33.33, rtol=1e-12)
    assert_allclose(tech.mwh_to_kg(33.33, 33.33), 1000.0, rtol=1e-12)
