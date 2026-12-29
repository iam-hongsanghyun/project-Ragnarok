"""Domain entities for the native physical-risk capability.

Ported and trimmed from climaterisk ``core/entities.py`` + ``core/enums.py`` and
``engines/base.py``. Field names follow the SHARED CONTRACT so the frontend, this
backend, and the CLIMADA worker all line up. The ``Portfolio`` is
the canonical session document — the frontend persists only a ``sessionId`` and
syncs the whole document back via PUT.
"""
from __future__ import annotations

import uuid
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

from backend.app.hook_registry.table import use

run_currency = use("utils.currency")


def _new_id() -> str:
    return uuid.uuid4().hex


class Peril(StrEnum):
    """Physical climate hazards. Values align with CLIMADA hazard types."""

    TROPICAL_CYCLONE = "tropical_cyclone"
    RIVER_FLOOD = "river_flood"
    WILDFIRE = "wildfire"
    EARTHQUAKE = "earthquake"
    WINDSTORM = "windstorm"


class RunStatus(StrEnum):
    """Lifecycle of a submitted physical-risk run."""

    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"


#: Water depth (m) of each point of a flood curve (``floodMdr``), and intensity (MMI) of each point of an earthquake curve (``eqMdr``).
FLOOD_DEPTH_M = (0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
EQ_MMI = (5.0, 6.0, 7.0, 8.0, 9.0, 10.0)


class RatingThreshold(BaseModel):
    """One row of a DSCR-to-rating grid: a rating applies when DSCR >= ``dscrMin``."""

    dscrMin: float = Field(description="Minimum DSCR for this rating (descending grid).")
    rating: str = Field(description="Credit rating label, e.g. 'AA'.")


class RatingGrid(BaseModel):
    """One DSCR-to-rating grid of the user, or one loaded from the finance library."""

    label: str = ""
    source: str = ""
    thresholds: list[RatingThreshold]


class FinancialProfile(BaseModel):
    """Project economics for the climate-risk-premium engine.

    Stated for the portfolio (``Portfolio.scenario.financialProfile``) and
    optionally per asset; an asset takes what it does not state from the portfolio.
    A field that is needed and stated in neither stops the calculation with its name. Ported from climaterisk
    ``core/entities.py::FinancialProfile`` (fields camelCased).
    """

    capex: float | None = Field(default=None, ge=0.0, description="Total capital outlay.")
    annualEbitda: float | None = Field(default=None, description="Baseline annual EBITDA.")
    horizonYears: int | None = Field(default=None, ge=1)
    debtFraction: float | None = Field(default=None, ge=0.0, le=1.0)
    debtTenorYears: int | None = Field(default=None, ge=1)
    riskFreeRate: float | None = Field(default=None, gt=-1.0)
    baselineSpreadBps: float | None = Field(default=None)
    baselineEquityRate: float | None = Field(default=None, gt=-1.0)
    taxRate: float | None = Field(
        default=None, description="Tax on EBITDA less straight-line depreciation; interest lowers it through the WACC. None = no tax."
    )
    depreciationYears: float | None = Field(default=None, gt=0.0, description="Years of straight-line depreciation; None = the horizon.")
    ebitdaGrowth: float | None = Field(
        default=None, gt=-1.0, description="Yearly growth of the EBITDA (below 0 = decline). None = the same every year."
    )
    repayment: Literal["annuity", "equal"] | None = Field(
        default=None, description="How the debt is repaid: a level payment (annuity, also when None) or equal parts of the principal."
    )
    ratingSpreads: dict[str, float] | None = Field(
        default=None, description="Credit spread (bps) by rating; needed for each rating the calculation reaches."
    )
    ratingMethod: str | None = Field(
        default=None,
        description="Id of the grid in ratingGrids that rates, or 'custom'. Superseded by ratingMethods.",
    )
    ratingMethods: list[str] | None = Field(
        default=None,
        description="Ids of the grids to compare (from ratingGrids, plus 'custom'). The first is the primary used for "
        "the headline and per-asset ratings. None = every grid that is stated.",
    )
    ratingGrids: dict[str, RatingGrid] | None = Field(
        default=None, description="DSCR-to-rating grids by id, entered or loaded from the finance library."
    )
    customRatingThresholds: list[RatingThreshold] | None = Field(
        default=None, description="User-defined DSCR-to-rating grid, used when 'custom' selected."
    )
    financialModel: str | None = Field(
        default=None,
        description="'generic' (default, any sector) or 'power_gen' (power plant — uses the "
        "generation fields and operational channels below).",
    )
    # --- power_gen generation economics (only used when financialModel == 'power_gen') ---
    capacityMw: float | None = Field(default=None, ge=0.0, description="Nameplate capacity (MW).")
    powerPrice: float | None = Field(default=None, description="Realised price per MWh.")
    capacityFactor: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Baseline (no-stress) capacity factor."
    )
    plantFuel: str | None = Field(
        default=None, description="Fuel/type (coal, lng, nuclear, ...): the row that is read when the generation library is loaded."
    )
    fixedOpex: float | None = Field(default=None, ge=0.0, description="Annual fixed O&M.")
    opexPerMwh: float | None = Field(default=None, description="Variable O&M per MWh.")
    # --- power_gen stressed-scenario channel magnitudes (fractions in [0, 1]) ---
    dispatchPenalty: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Policy capacity-factor reduction (dispatch)."
    )
    outageRate: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Forced-outage fraction (wildfire/storm)."
    )
    capacityDerate: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Capacity/water derate (drought)."
    )
    efficiencyLoss: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Efficiency derate (heat)."
    )


class Asset(BaseModel):
    """A located facility — one CLIMADA exposure point.

    Seeded one-per generator / storage_unit from the current Ragnarok model.
    """

    id: str = Field(default_factory=_new_id)
    name: str = "Untitled asset"
    kind: str = Field(default="generator", description="'generator' | 'storage' | 'link' | 'line' | 'transformer' | 'store'.")
    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)
    value: float = Field(ge=0.0, description="Asset value at risk, in the currency of the project.")
    vulnerabilityClass: str = Field(
        default="",
        description="Vulnerability class: the name of the damage curves in the scenario's vulnerabilityOverrides.",
    )
    carrier: str = Field(default="", description="Source PyPSA carrier (provenance).")
    geometry: dict[str, Any] | None = Field(
        default=None, description="GeoJSON footprint (a line between two buses); None = the point lat/lon."
    )
    sector: str = Field(
        default="",
        description="Sector id (libraries.sectors): its emission factor and its place in the input-output table. "
        "Blank = the sector of the scenario.",
    )
    supplierCountry: str | None = Field(
        default=None, description="ISO3 country of the asset's suppliers, for the supply-chain run. None = the scenario's."
    )
    annualEmissionsTco2e: float | None = Field(
        default=None,
        description="Reported Scope-1 emissions (tCO2e/yr), below 0 for a net removal; if None, asset value x the factor "
        "of its sector (scenario.sectorFactors).",
    )
    financialProfile: FinancialProfile | None = Field(
        default=None, description="Per-asset climate-risk-premium override (optional)."
    )


class VulnerabilityOverride(BaseModel):
    """The damage curves of one vulnerability class, entered or loaded from the library.

    A run needs the curves of its perils for each class of the assets; one that is not stated stops the run with its name.
    """

    label: str | None = Field(default=None, description="Name of the class.")

    tcVHalf: float | None = Field(default=None, gt=0.0)
    wfMaxMdd: float | None = Field(default=None, ge=0.0, le=1.0)
    floodMdr: list[float] | None = None
    eqMdr: list[float] | None = Field(
        default=None, description="Earthquake: mean damage ratio at each MMI breakpoint."
    )


class DamageCurve(BaseModel):
    """Damage of a peril by its intensity, as a share of the class's largest damage (``wfMaxMdd``)."""

    intensity: list[float] = Field(min_length=2)
    damage: list[float] = Field(min_length=2)

    @model_validator(mode="after")
    def _same_length(self) -> DamageCurve:
        if len(self.intensity) != len(self.damage):
            raise ValueError("a damage curve needs one damage for each intensity")
        return self


class HazardOptions(BaseModel):
    """What the CLIMADA worker reads besides the scenario and the years. Each entry says what None means."""

    returnPeriods: list[float] | None = Field(default=None, description="Return periods of the loss curve (years). None = 10, 25, 50, 100, 250.")
    tcFutureMethod: Literal["data", "knutson"] | None = Field(
        default=None, description="Future cyclones from the published sets (data, also when None) or present ones scaled (knutson)."
    )
    tcRefYear: int | None = Field(default=None, description="Year of the cyclone set: 2040, 2060 or 2080. None = the nearest to the horizon.")
    rfScenario: str | None = Field(default=None, description="Scenario of the river-flood set: rcp26, rcp60 or rcp85. None = the mapped one.")
    rfYearRange: str | None = Field(default=None, description="Years of the river-flood set, as 2030_2050. None = those of the horizon.")
    windstormImpf: str | None = Field(default=None, description="Windstorm damage function: schwierz or welker. Needed for a European windstorm.")
    windstormGcm: str | None = Field(default=None, description="Climate model of the windstorm set. Needed when more than one is published; the message names them.")
    seaLevelRiseM: float | None = Field(default=None, description="Sea-level rise added to a cyclone surge (m).")
    lineResolutionDeg: float | None = Field(default=None, gt=0.0, description="Distance between the points of a line (degrees). None = 0.02.")
    linePoints: int | None = Field(default=None, ge=1, description="Most points of one line. None = 64.")
    exposureRange: float | None = Field(default=None, description="Uncertainty: share up and down of the asset value. None = certain.")
    vulnerabilityRange: float | None = Field(default=None, description="Uncertainty: share up and down of the damage curve. None = certain.")
    frequencyRange: float | None = Field(default=None, description="Uncertainty: share up and down of the event frequency. None = certain.")
    nSamples: int | None = Field(default=None, ge=2, description="Uncertainty: base number of the Sobol design. None = 50.")
    calibrationMaxVHalf: float | None = Field(default=None, gt=25.7, description="Calibration: highest half-damage wind speed tried (m/s). None = 200.")
    wfSteepness: float | None = Field(default=None, gt=0.0, description="Steepness of the wildfire damage curve (1/K). Needed for a wildfire.")
    wfMidpointK: float | None = Field(default=None, gt=0.0, description="Brightness temperature at half the largest wildfire damage (K). Needed for a wildfire.")


class ScenarioConfig(BaseModel):
    """Persisted scenario + run configuration for a portfolio.

    Merges climaterisk's ``Scenario`` and ``RunConfig`` session fields (camelCased).
    Every field has a default so Phase-0 documents (no ``scenario`` key) still validate.
    """

    perils: list[str] = Field(
        default_factory=list,
        description="Selected peril ids (libraries.perils).",
    )
    climate: str = Field(default="", description="Climate scenario id (RCP/SSP).")
    transition: str = Field(
        default="", description="NGFS transition scenario whose carbon prices were loaded last."
    )
    horizonYear: int | None = Field(default=None, description="Future horizon the run targets.")
    anchorYears: list[int] = Field(default_factory=list)
    discountRate: float | None = Field(default=None, gt=-1.0, description="None = the discount rate of the project (Settings).")
    usdRate: float | None = Field(
        default=None, gt=0.0,
        description="Units of the project's currency for one USD: converts what is loaded from a library in USD. Not needed in a USD project.",
    )
    carbonPrices: dict[int, float] | None = Field(
        default=None, description="Carbon-price path: year -> project currency per tCO2, linear in between."
    )
    sectorFactors: dict[str, float] | None = Field(
        default=None, description="Emission factors: sector id -> tCO2e per year and million of the project's currency."
    )
    catalogCurves: dict[str, DamageCurve] = Field(
        default_factory=dict, description="Damage curve of a peril that is read from the local hazard catalog: peril id -> curve."
    )
    supplierCountry: str | None = Field(
        default=None, description="ISO3 country of the suppliers of every asset that states none, for the supply-chain run."
    )
    mriotType: str | None = Field(default=None, description="Input-output table of the supply-chain run: WIOD16, OECD23 or EXIOBASE3.")
    mriotYear: int | None = Field(default=None, description="Year of the input-output table.")
    transitionFromYear: int | None = Field(default=None, description="First year of the carbon costs. None = first of the price path.")
    transitionToYear: int | None = Field(default=None, description="Last year of the carbon costs. None = last of the price path.")
    hazard: HazardOptions | None = Field(default=None, description="Options of the CLIMADA worker.")
    sector: str = Field(
        default="", description="Sector id for assets that carry none."
    )
    vulnerabilityOverrides: dict[str, VulnerabilityOverride] = Field(
        default_factory=dict, description="Damage curves by vulnerability class (class id -> curves)."
    )
    financialProfile: FinancialProfile | None = Field(
        default=None, description="Portfolio-level CRP project economics."
    )


class Portfolio(BaseModel):
    """The session model — a named set of assets keyed by session id."""

    sessionId: str = Field(default_factory=_new_id)
    currency: str = Field(description="ISO code of the project's currency, of every amount here. Written by the server.")
    assets: list[Asset] = Field(default_factory=list)
    scenario: ScenarioConfig = Field(default_factory=ScenarioConfig)
    notes: list[str] = Field(default_factory=list, description="How the assets were read from the model: values, classes, units left out.")

    @model_validator(mode="before")
    @classmethod
    def _currency_of_an_old_file(cls, data: Any) -> Any:
        """A portfolio saved before 2026-12-24 names the currency on each asset."""
        if isinstance(data, dict) and not data.get("currency"):
            named = [a["currency"] for a in data.get("assets") or [] if isinstance(a, dict) and a.get("currency")]
            if named or "sessionId" in data:
                return {**data, "currency": named[0] if named else run_currency.DEFAULT.code}
        return data


class AssetImpact(BaseModel):
    """Per-asset expected annual impact (the ``eai_exp`` map layer)."""

    assetId: str
    eai: float = Field(description="Expected annual impact, in the run's currency.")


class FreqCurve(BaseModel):
    """Exceedance / return-period curve (CLIMADA ``calc_freq_curve``).

    ``returnPeriods`` and ``losses`` are always equal length (one loss per RP).
    """

    returnPeriods: list[float] = Field(default_factory=list)
    losses: list[float] = Field(default_factory=list)


class PhysicalRunResult(BaseModel):
    """Engine output for one peril within a run."""

    peril: str
    perAsset: list[AssetImpact] = Field(default_factory=list)
    aaiAgg: float | None = Field(
        default=0.0,
        description="Average annual impact over the portfolio. None when the peril was not modelled.",
    )
    freqCurve: FreqCurve = Field(default_factory=FreqCurve)
    deltaPct: float | None = Field(
        default=None, description="(future - present) / present, in %, vs the present-day baseline."
    )
    detail: str | None = Field(
        default=None,
        description="Set (``failed: <reason>``) when this peril was NOT MODELLED: its damage is "
        "unknown, not zero, and it carries no numbers. None for a clean block.",
    )

    note: str | None = Field(default=None, description="The hazard data used, and what stood in for what was asked.")

    @property
    def modelled(self) -> bool:
        """False when CLIMADA failed on this peril."""
        return not (self.detail or "").startswith("failed: ")

    @model_validator(mode="after")
    def _no_numbers_when_failed(self) -> PhysicalRunResult:
        """Runs saved before 2026-12-17 hold a failed peril as 0; read it as None."""
        if not self.modelled:
            self.aaiAgg = None
        return self


class PhysicalRunOutput(BaseModel):
    """The full engine output for one run (one result per requested peril)."""

    kind: Literal["physical"] = "physical"
    currency: str
    perils: list[PhysicalRunResult] = Field(default_factory=list)
    detail: str | None = Field(
        default=None,
        description="Engine note; names the perils that were not modelled.",
    )


class Scenario(BaseModel):
    """The scenario context a run is evaluated under."""

    rcp: str = ""
    horizon: int | None = None


# ── worker-gated run kinds (request params + result shapes) ───────────────────
# Field names mirror climaterisk ``engines/base.py`` (camelCased) as the CLIMADA worker
# returns them. Multi-peril outputs wrap the upstream
# single-peril result in a ``perils`` list, matching PhysicalRunOutput's layout.


class MeasureSpec(BaseModel):
    """A user-defined adaptation measure (cost-benefit input; base.py ``MeasureSpec``)."""

    name: str
    cost: float
    damageReduction: float = Field(default=0.0, le=1.0, description="Fractional MDD cut; below 0 = more damage.")
    hazardFreqCutoff: float = Field(default=0.0, ge=0.0)
    riskTransfAttach: float = Field(default=0.0, ge=0.0, description="Insurance deductible.")
    riskTransfCover: float = Field(default=0.0, ge=0.0, description="Insurance cover/limit.")


class UncertaintyPerilBand(BaseModel):
    """Monte-Carlo AAI bands for one peril (base.py ``UncertaintyResult``, per peril)."""

    peril: str
    futureYear: int | None = None
    aaiMean: float = 0.0
    aaiStd: float = 0.0
    aaiP5: float = 0.0
    aaiP50: float = 0.0
    aaiP95: float = 0.0
    distribution: list[float] = Field(default_factory=list)
    sensitivity: dict[str, float] = Field(default_factory=dict)
    sensitivityS1: dict[str, float] = Field(default_factory=dict)
    sensitivitySt: dict[str, float] = Field(default_factory=dict)
    sensitivityMethod: str = "sobol"
    presentAai: float | None = None
    deltaMean: float | None = None
    deltaP5: float | None = None
    deltaP95: float | None = None
    detail: str | None = None


class UncertaintyResult(BaseModel):
    """Engine output for a Monte-Carlo uncertainty run (one band per requested peril)."""

    kind: Literal["uncertainty"] = "uncertainty"
    status: str = "ok"
    currency: str
    nSamples: int = 0
    perils: list[UncertaintyPerilBand] = Field(default_factory=list)
    detail: str | None = None


class MeasureResult(BaseModel):
    """Per-measure cost-benefit outcome (base.py ``MeasureResult``)."""

    name: str
    cost: float
    benefit: float = Field(description="NPV of averted damage over the horizon.")
    benefitCostRatio: float | None = None


class CostBenefitResult(BaseModel):
    """Engine output for an adaptation cost-benefit run (base.py ``CostBenefitResult``)."""

    kind: Literal["cost-benefit"] = "cost-benefit"
    status: str = "ok"
    peril: str = "tropical_cyclone"
    futureYear: int | None = None
    discountRate: float
    currency: str
    totClimateRisk: float = Field(default=0.0, description="NPV of unaverted climate risk.")
    measures: list[MeasureResult] = Field(default_factory=list)
    detail: str | None = None


class SupplyChainSector(BaseModel):
    """Indirect (rippled) loss attributed to one sector."""

    sector: str
    indirect: float


class SupplyChainResult(BaseModel):
    """Engine output for a supply-chain indirect-impact run (base.py ``SupplyChainResult``)."""

    kind: Literal["supply-chain"] = "supply-chain"
    status: str = "ok"
    mriot: str = ""
    currency: str
    unit: str | None = Field(default=None, description="Unit of every loss here, e.g. 'USD per year'.")
    totalDirect: float = Field(
        default=0.0, description="Expected yearly direct loss of the portfolio, currency per year."
    )
    directPropagated: float | None = Field(
        default=None,
        description="Part of totalDirect placed in the I/O table; assets left out are named in `detail`.",
    )
    totalIndirect: float = Field(
        default=0.0,
        description="Expected yearly output lost beyond the direct loss, currency per year.",
    )
    amplification: float | None = Field(
        default=None, description="totalIndirect / directPropagated."
    )
    bySector: list[SupplyChainSector] = Field(default_factory=list)
    detail: str | None = None


class CalibrationResult(BaseModel):
    """Engine output for an impact-function calibration run (base.py ``CalibrationResult``)."""

    kind: Literal["calibration"] = "calibration"
    status: str = "ok"
    peril: str = "tropical_cyclone"
    country: str = ""
    param: str = "v_half"
    initial: float | None = None
    calibrated: float = 0.0
    observedAnnualLoss: float = 0.0
    detail: str | None = None


class ForecastSeriesPoint(BaseModel):
    """One step of the near-term expected-impact series."""

    label: str
    value: float


class ForecastResult(BaseModel):
    """Engine output for an operational forecast run (base.py ``ForecastResult`` + series)."""

    kind: Literal["forecast"] = "forecast"
    status: str = "ok"
    peril: str = "tropical_cyclone"
    nTracks: int = 0
    totalImpact: float = Field(default=0.0, description="Ensemble-mean forecast impact.")
    currency: str
    perAsset: list[AssetImpact] = Field(default_factory=list)
    series: list[ForecastSeriesPoint] = Field(
        default_factory=list, description="Near-term expected impact per season."
    )
    detail: str | None = None


RunResult = Annotated[
    PhysicalRunOutput | UncertaintyResult | CostBenefitResult | SupplyChainResult | CalibrationResult | ForecastResult,
    Field(discriminator="kind"),
]

RUN_KINDS: tuple[str, ...] = (
    "physical",
    "uncertainty",
    "cost-benefit",
    "supply-chain",
    "calibration",
    "forecast",
)


class Run(BaseModel):
    """A submitted physical-risk run and (once finished) its engine output."""

    id: str = Field(default_factory=_new_id)
    kind: str = "physical"
    status: str = RunStatus.QUEUED.value
    result: RunResult | None = None
    error: str | None = None
