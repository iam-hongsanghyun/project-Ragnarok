"""Write the values of one shipped library into the inputs of a portfolio, on the user's word.

No calculation reads a value from the libraries. This is the only way in: the user names a library, its values are written into the scenario of the
portfolio, and there they are seen, edited and removed like any other input. Values in USD are converted with the exchange rate the user stated.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.results.analysis import missing

from .entities import (
    DamageCurve,
    FinancialProfile,
    HazardOptions,
    Portfolio,
    RatingGrid,
    RatingThreshold,
    ScenarioConfig,
    VulnerabilityOverride,
)
from .libraries import libraries_payload, load_libraries


def _usd_rate(portfolio: Portfolio, what: str) -> float:
    if portfolio.scenario.usdRate is not None:
        return portfolio.scenario.usdRate
    if portfolio.currency == "USD":
        return 1.0
    raise missing(f"The {portfolio.currency} for one USD", f"Results > Climate risk > Scenarios (usdRate); {what} of the library are in USD")


def _one_of(item: str | None, allowed: list[str], what: str) -> str:
    if item not in allowed:
        raise ValueError(f"{'No' if not item else repr(item) + ' is no'} {what}: name one of {', '.join(allowed)}.")
    return item


def _profile(config: ScenarioConfig, **values: Any) -> dict[str, Any]:
    return {"financialProfile": (config.financialProfile or FinancialProfile()).model_copy(update=values)}


def _vulnerability(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    library = {c["id"]: c for c in libraries_payload()["vulnerabilityClasses"]}
    of_assets = sorted({a.vulnerabilityClass for a in p.assets if a.vulnerabilityClass})
    curves = dict(p.scenario.vulnerabilityOverrides)
    for name in classes or of_assets:
        row = library[_one_of(item or name, list(library), f"library class for '{name}'")]
        curves[name] = VulnerabilityOverride(
            label=(curves[name].label if name in curves else None), tcVHalf=row["tcVHalf"], wfMaxMdd=row["wfMaxMdd"], floodMdr=row["floodMdr"], eqMdr=row["eqMdr"],
        )
    return {"vulnerabilityOverrides": curves}


def _hazard_curves(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    raw = load_libraries()["hazard_curves"]
    out: dict[str, Any] = {}
    names = [_one_of(item, ["wildfire", *raw["catalog"]], "peril with a library curve")] if item else ["wildfire", *raw["catalog"]]
    if "wildfire" in names:
        out["hazard"] = (p.scenario.hazard or HazardOptions()).model_copy(update={"wfSteepness": raw["wildfire"]["steepness_per_k"], "wfMidpointK": raw["wildfire"]["midpoint_k"]})
    loaded = {n: DamageCurve(intensity=raw["catalog"][n]["intensity"], damage=raw["catalog"][n]["damage"]) for n in names if n != "wildfire"}
    if loaded:
        out["catalogCurves"] = {**p.scenario.catalogCurves, **loaded}
    return out


def _emission_factors(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    rate = _usd_rate(p, "the emission factors")
    rows = {s["id"]: float(s["emission_intensity_tco2e_per_musd"]) / rate for s in load_libraries()["sectors"]["sectors"]}
    chosen = {_one_of(item, list(rows), "sector of the library"): rows[item]} if item else rows
    return {"sectorFactors": {**(p.scenario.sectorFactors or {}), **chosen}}


def _carbon_prices(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    paths = load_libraries()["carbon_prices"]["prices"]
    path = paths[_one_of(item, list(paths), "NGFS scenario")]
    rate = _usd_rate(p, "the carbon prices")
    return {"transition": item, "carbonPrices": {int(y): float(v) * rate for y, v in path.items()}}


def _financing(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    v = {k: row["value"] for k, row in load_libraries()["finance_reference"]["financing_defaults"].items()}
    return _profile(
        p.scenario, horizonYears=v["horizon_years"], debtFraction=v["debt_fraction"], debtTenorYears=v["debt_tenor_years"],
        riskFreeRate=v["risk_free_rate"], baselineSpreadBps=v["baseline_spread_bps"], baselineEquityRate=v["baseline_equity_rate"],
    )


def _rating_grids(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    methods = load_libraries()["finance_reference"]["rating_methods"]
    had = (p.scenario.financialProfile or FinancialProfile()).ratingGrids or {}
    names = [_one_of(item, list(methods), "rating grid")] if item else list(methods)
    return _profile(p.scenario, ratingGrids={**had, **{
        n: RatingGrid(label=methods[n]["label"], source=methods[n].get("source", ""),
                      thresholds=[RatingThreshold(dscrMin=t["dscr_min"], rating=t["rating"]) for t in methods[n]["thresholds"]])
        for n in names
    }})


def _rating_spreads(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    had = (p.scenario.financialProfile or FinancialProfile()).ratingSpreads or {}
    return _profile(p.scenario, ratingSpreads={**had, **{r["rating"]: float(r["spread_bps"]) for r in load_libraries()["finance_reference"]["rating_spreads_bps"]}})


def _generation(p: Portfolio, item: str | None, classes: list[str] | None) -> dict[str, Any]:
    rows = load_libraries()["finance_channels"]["generation_defaults"]
    factors = {k: v for k, v in rows["capacity_factor_by_fuel"].items() if not k.startswith("_")}
    fuel = _one_of(item or (p.scenario.financialProfile.plantFuel if p.scenario.financialProfile else None), list(factors), "fuel of the library")
    return _profile(p.scenario, plantFuel=fuel, capacityFactor=factors[fuel], opexPerMwh=rows["opex_per_mwh"]["value"] * _usd_rate(p, "the operating costs"))


#: Library -> what it writes and what ``item`` picks in it.
LIBRARIES: dict[str, tuple[Callable[[Portfolio, str | None, list[str] | None], dict[str, Any]], str]] = {
    "vulnerability": (_vulnerability, "damage curves of the classes named in 'classes' (blank = those of the assets), from the library class 'item' (blank = the one of the same name)"),
    "hazard_curves": (_hazard_curves, "shape of the wildfire curve and the curves of the perils of the hazard catalog; 'item' = one peril"),
    "emission_factors": (_emission_factors, "emission factor of each sector; 'item' = one sector"),
    "carbon_prices": (_carbon_prices, "carbon-price path of the NGFS scenario 'item'"),
    "financing": (_financing, "horizon, debt share, tenor, risk-free rate, spread and cost of equity"),
    "rating_grids": (_rating_grids, "DSCR-to-rating grids; 'item' = one grid"),
    "rating_spreads": (_rating_spreads, "credit spread of each rating"),
    "generation": (_generation, "capacity factor of the fuel 'item' (blank = plantFuel) and the operating cost per MWh"),
}


def load_into(portfolio: Portfolio, library: str, item: str | None = None, classes: list[str] | None = None) -> Portfolio:
    """The portfolio with the values of ``library`` written into its scenario, over what was there.

    Args:
        portfolio: The portfolio of the session.
        library: A key of :data:`LIBRARIES`.
        item: The entry of the library, where it has several.
        classes: For ``vulnerability``, the classes that get the curves.

    Raises:
        ValueError: an unknown library or entry, or no exchange rate for values in USD.
    """
    fill, _ = LIBRARIES[_one_of(library, list(LIBRARIES), "library")]
    return portfolio.model_copy(update={"scenario": portfolio.scenario.model_copy(update=fill(portfolio, item or None, classes))})
