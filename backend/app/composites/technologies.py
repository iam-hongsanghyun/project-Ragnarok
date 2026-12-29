"""The technology values of the plant types: which ones there are and what a blank one means.

A plant is built from the values the user states and from nothing else (:func:`resolve_parameters`). A blank value has its neutral meaning: efficiency 1, no
end of life, no minimum load, no ramp limit, no start-up cost. A cost and a price have none: the builder refuses the plant where it needs one
(:func:`require`), and leaves the column out where it does not.

The heating values below are properties of the pure gases and part of the formulas.
"""

from __future__ import annotations

import math
from typing import Any

FUELS = "fuels"

#: Lower heating values (MJ/Nm3 and kWh/kg) of pure hydrogen and methane, and the hours of a year of 365 days.
CONSTANTS = {"h2_lhv_mj_per_nm3": 10.78, "ch4_lhv_mj_per_nm3": 35.8, "h2_lhv_kwh_per_kg": 33.33, "hours_per_year": 8760.0}


def _p(label: str, unit: str, neutral: float | None, blank: str, help_: str | None = None) -> dict[str, Any]:
    return {"label": label, "unit": unit, "neutral": neutral, "blank": blank, **({"help": help_} if help_ else {})}


_TURBINE = {
    "efficiency": _p("Rated efficiency", "per unit (LHV)", 1.0, "1: no loss"),
    "capex": _p("Overnight cost", "currency/kW_el", None, "none written; needed when the solver sizes the plant"),
    "fom": _p("Fixed O&M", "% of the overnight cost per year", None, "none"),
    "vom": _p("Variable O&M", "currency/MWh_el", None, "none"),
    "lifetime": _p("Lifetime", "years", None, "no end of life"),
    "min_load": _p("Minimum load while running", "per unit of capacity", 0.0, "none", "Used with unit commitment."),
    "ramp_rate": _p("Ramp rate", "% of capacity per minute", None, "no limit", "Used with unit commitment."),
    "start_up_cost": _p("Start-up cost", "currency/MW_el per start", 0.0, "none", "Used with unit commitment."),
    "min_up_time": _p("Minimum up time", "h", 0.0, "none", "Used with unit commitment."),
    "min_down_time": _p("Minimum down time", "h", 0.0, "none", "Used with unit commitment."),
}

#: Every value a plant type takes: ``neutral`` is what a blank one counts as (``None``: it is absent), ``blank`` the same in words for the form.
PARAMETERS: dict[str, dict[str, dict[str, Any]]] = {
    "ccgt": _TURBINE,
    "ocgt": _TURBINE,
    "bess": {
        "inverter_capex": _p("Overnight cost of the inverter", "currency/kW", None, "none written; needed when the solver sizes the battery"),
        "inverter_fom": _p("Fixed O&M of the inverter", "% of its cost per year", None, "none"),
        "inverter_lifetime": _p("Lifetime of the inverter", "years", None, "no end of life"),
        "storage_capex": _p("Overnight cost of the storage", "currency/kWh", None, "none written; needed when the solver sizes the battery"),
        "storage_lifetime": _p("Lifetime of the storage", "years", None, "no end of life"),
        "efficiency_one_way": _p("One-way efficiency", "per unit", 1.0, "1: no loss"),
        "max_hours": _p("Duration", "h", None, "must be stated"),
    },
    FUELS: {
        "gas_price": _p("Gas price", "currency/MWh_th (LHV)", None, "must be stated where the plant buys gas"),
        "h2_price": _p("H2 price", "currency/MWh (LHV)", None, "must be stated where the plant buys hydrogen"),
        "gas_co2": _p("CO2 factor of gas", "tCO2/MWh_th (LHV)", None, "the factor of the model's gas carrier"),
        "h2_co2": _p("CO2 factor of H2", "tCO2/MWh (LHV)", 0.0, "0: none at the plant"),
        "h2_derate_efficiency_per_share": _p("Efficiency lost with H2", "efficiency points at 100 % H2 energy share", 0.0, "0: off"),
        "h2_derate_capacity_per_share": _p("Capacity lost with H2", "per unit of capacity at 100 % H2 energy share", 0.0, "0: off"),
    },
}

#: Values that have a field of their own on the form, by the key of that field. The list of technology values leaves them out.
OWN_FIELDS = {"efficiency": "efficiency", "efficiency_one_way": "efficiency", "max_hours": "maxHours", "gas_price": "gasPrice", "h2_price": "h2Price"}


def constants() -> dict[str, float]:
    """The physical constants of the formulas, keyed by name (the unit is in the name)."""
    return dict(CONSTANTS)


def resolve_parameters(stated: dict[str, Any] | None) -> dict[str, dict[str, float | None]]:
    """``{technology: {parameter: value}}``: what the user stated (``"ccgt.efficiency": 0.6``), the rest neutral or ``None`` for absent.

    Raises:
        ValueError: unknown technology or parameter, or a non-finite / non-numeric value.
    """
    params: dict[str, dict[str, float | None]] = {t: {n: p["neutral"] for n, p in body.items()} for t, body in PARAMETERS.items()}
    for key, raw in (stated or {}).items():
        tech, _, name = str(key).partition(".")
        if tech not in params or name not in params[tech]:
            raise ValueError(f"Unknown plant parameter {key!r}. A plant takes: {', '.join(f'{t}.{n}' for t, body in PARAMETERS.items() for n in body)}.")
        if raw is None or raw == "":
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Parameter {key!r} must be a number, got {raw!r}.") from exc
        if not math.isfinite(value):
            raise ValueError(f"Parameter {key!r} must be finite.")
        if name.endswith("lifetime") and value <= 0:
            raise ValueError(f"Parameter {key!r} must be above 0 years; blank means no end of life.")
        params[tech][name] = value
    return params


def form_entries(*names: str) -> list[dict[str, Any]]:
    """The values of ``names`` for the form: key, label, unit and what a blank one means; without those that have a field of their own."""
    return [{"key": f"{t}.{n}", "technology": t, **{k: v for k, v in p.items() if k != "neutral"}}
            for t in names for n, p in PARAMETERS[t].items() if n not in OWN_FIELDS]
