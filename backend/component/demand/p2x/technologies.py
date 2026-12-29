"""The technology values of the P2X chains: which ones there are, what a blank one means, the data file a user may load, and unit helpers.

A chain is built from the values the user states (``params``) and from nothing else. A blank value has its neutral meaning: an electrolyser or a synthesis
without loss, no end of life, no other input. A value the chain cannot do without (a cost where the solver chooses the size, the nitrogen of ammonia) is refused
by name (:func:`need`).

``technologies.json`` holds example values with their sources. No calculation reads it: :func:`load_values` returns them as ``params`` when the user asks for them.
``RAGNAROK_P2X_TECHNOLOGIES_FILE`` names another file of the same schema.

Units are explicit strings on every value; the conversions the chains need are the few functions below, each documented with its units.

Algorithm (annualised fixed cost with FOM folded into the overnight cost):
    $$K_{eq} = K\\,\\Bigl(1 + \\frac{f}{a(r,L)}\\Bigr),\\qquad a = c(r,L)$$
    ASCII: K_eq = K * (1 + f / a(r, L)); a = capital recovery factor (backend/app/discounting).
    K = overnight cost (currency per unit capacity), f = fixed O&M (fraction of K per year),
    r = discount rate (1/a), L = lifetime (a). The app annualises ``capital_cost`` with
    ``a(r, L)`` and pro-rates it to the modelled window, so K_eq * a = K * (a + f) is the
    annual capital-plus-FOM charge per unit capacity.
"""

from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from backend.app.hook_registry.table import use

capital_recovery_factor = use("discounting.capital_recovery_factor")

BUNDLED_FILE = Path(__file__).with_name("technologies.json")
ENV_FILE = "RAGNAROK_P2X_TECHNOLOGIES_FILE"


def technologies_path() -> Path:
    """The data file in use: ``RAGNAROK_P2X_TECHNOLOGIES_FILE`` or the bundled one."""
    named = os.environ.get(ENV_FILE, "").strip()
    return Path(named).expanduser() if named else BUNDLED_FILE


@lru_cache(maxsize=4)
def _load(path: str, stamp: float) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("schema") != 1 or "technologies" not in data:
        raise ValueError(f"{path}: not a P2X technologies file (schema 1 expected).")
    return data


def load_technologies() -> dict[str, Any]:
    """The parsed data file (cached per path and modification time)."""
    path = technologies_path()
    return _load(str(path), path.stat().st_mtime)


#: Heating values (kWh/kg, lower), density and hours: properties of pure substances and part of the formulas. The e-fuel is a mixture, so its own are inputs.
CONSTANTS = {"h2_lhv_kwh_per_kg": 33.33, "nh3_lhv_kwh_per_kg": 5.17, "meoh_lhv_kwh_per_kg": 5.54, "meoh_density_t_per_m3": 0.79, "hours_per_year": 8760.0}
EFUEL = "efuel"


def _p(label: str, unit: str, neutral: float | None, blank: str) -> dict[str, Any]:
    return {"label": label, "unit": unit, "neutral": neutral, "blank": blank}


_SIZED = "must be stated when the solver chooses the size; the levelised cost needs it"
_NEEDED = "must be stated"


def _fixed(unit: str, blank: str = _SIZED) -> dict[str, dict[str, Any]]:
    return {"capex": _p("Overnight cost", unit, None, blank), "fom": _p("Fixed O&M", "% of the overnight cost per year", None, "none"),
            "lifetime": _p("Lifetime", "years", None, "no end of life")}


_ELECTROLYSER = {
    "specific_energy": _p("Electricity per kg of H2", "kWh_el/kg_H2", CONSTANTS["h2_lhv_kwh_per_kg"], "33.33: no loss"), **_fixed("currency/kW_el"),
    "stack_capex": _p("Cost of a stack replacement", "currency/kW_el", None, "none"),
    "stack_lifetime_hours": _p("Lifetime of a stack", "h of operation", None, "no replacement"),
    "water_use": _p("Water use", "kg_H2O/MWh_el", 0.0, "none"), "availability": _p("Availability", "per unit", None, "1: always available"),
    "min_load": _p("Minimum load", "% of nominal input", None, "none"),
}
_CAPTURE = {
    "el_input": _p("Electricity", "MWh_el/t_CO2", 0.0, "none"), "compression_el": _p("Electricity for compression", "MWh_el/t_CO2", 0.0, "none"),
    "heat_input": _p("Heat", "MWh_th/t_CO2", 0.0, "none"), "heat_cop": _p("Heat per unit of electricity", "per unit", 1.0, "1: heated by electricity"),
    **_fixed("currency/(t_CO2/h)", _NEEDED), "vom": _p("Variable O&M", "currency/t_CO2", None, "none"),
}


def _synthesis(product: str, feed: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {"h2_input": _p("Hydrogen", f"MWh_H2/MWh_{product}", 1.0, "1: no loss"), "el_input": _p("Electricity", f"MWh_el/MWh_{product}", 0.0, "none"), **feed,
            **_fixed(f"currency/kW_{product}"), "vom": _p("Variable O&M", f"currency/MWh_{product}", None, "none")}


#: Every value a chain takes: ``neutral`` is what a blank one counts as (``None``: it is absent), ``blank`` the same in words for the form.
PARAMETERS: dict[str, dict[str, Any]] = {
    "electrolyser_aec": {"label": "Alkaline electrolyser", "parameters": _ELECTROLYSER},
    "electrolyser_pem": {"label": "PEM electrolyser", "parameters": _ELECTROLYSER},
    "h2_compressor": {"label": "H2 compressor", "parameters": {"specific_energy_el": _p("Electricity", "MWh_el/MWh_H2", 0.0, "none"), **_fixed("currency/kW_H2", _NEEDED)}},
    "h2_storage_tank": {"label": "H2 tank with its compressor", "parameters": _fixed("currency/kWh_H2")},
    "h2_storage_tank_bare": {"label": "H2 tank without compressor", "parameters": _fixed("currency/kWh_H2")},
    "h2_storage_cavern": {"label": "H2 salt cavern", "parameters": _fixed("currency/kWh_H2")},
    "asu": {"label": "Air separation (N2)", "parameters": {"specific_energy_el": _p("Electricity", "MWh_el/t_N2", None, _NEEDED), **_fixed("currency/(t_N2/h)", _NEEDED)}},
    "haber_bosch": {"label": "Ammonia synthesis", "parameters": _synthesis("NH3", {"n2_input": _p("Nitrogen", "t_N2/MWh_NH3", None, _NEEDED)})},
    "methanolisation": {"label": "Methanol synthesis", "parameters": _synthesis("MeOH", {"co2_input": _p("CO2", "t_CO2/MWh_MeOH", None, _NEEDED)})},
    "fischer_tropsch": {"label": "E-fuel synthesis", "parameters": _synthesis("FT", {"co2_input": _p("CO2", "t_CO2/MWh_FT", None, _NEEDED)})},
    EFUEL: {"label": "E-fuel", "parameters": {"lhv": _p("Lower heating value", "kWh/kg", None, _NEEDED), "density": _p("Density", "t/m3", None, "no cost per litre; must be stated for a tank with a cost")}},
    "co2_dac": {"label": "Direct air capture", "parameters": _CAPTURE},
    "co2_point": {"label": "CO2 capture at a point source", "parameters": _CAPTURE},
    "nh3_storage": {"label": "Ammonia tank", "parameters": _fixed("currency/MWh_NH3")},
    "meoh_storage": {"label": "Methanol tank", "parameters": {("capex_per_m3" if k == "capex" else k): v for k, v in _fixed("currency/m3").items()}},
    "efuel_storage": {"label": "E-fuel tank", "parameters": {("capex_per_m3" if k == "capex" else k): v for k, v in _fixed("currency/m3").items()}},
    "water": {"label": "Water", "parameters": {"supply_cost": _p("Price of water", "currency/m3", None, "must be stated with a water use")}},
}


def constants() -> dict[str, float]:
    """The physical constants of the formulas, keyed by name (the unit is in the name)."""
    return dict(CONSTANTS)


def resolve_parameters(stated: dict[str, Any] | None) -> dict[str, dict[str, float | None]]:
    """``{technology: {parameter: value}}``: what the user stated (``"electrolyser_aec.capex": 600``, in the currency of the project), the rest neutral or ``None`` for absent.

    Raises:
        ValueError: an unknown technology or parameter, a non-numeric or negative value, or a lifetime or input of 0.
    """
    params: dict[str, dict[str, float | None]] = {t: {n: p["neutral"] for n, p in body["parameters"].items()} for t, body in PARAMETERS.items()}
    for key, raw in (stated or {}).items():
        tech, _, name = str(key).partition(".")
        if tech not in params or name not in params[tech]:
            known = f"{tech} takes: {', '.join(params[tech])}" if tech in params else f"the technologies are: {', '.join(params)}"
            raise ValueError(f"Unknown P2X parameter {key!r}; {known}.")
        if raw is None or raw == "":
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Parameter {key!r} must be a number, got {raw!r}.") from exc
        if not math.isfinite(value):
            raise ValueError(f"Parameter {key!r} must be finite.")
        if value <= 0 and name in ("lifetime", "stack_lifetime_hours", "specific_energy", "h2_input", "heat_cop", "lhv", "density"):
            raise ValueError(f"Parameter {key!r} must be above 0, got {value:g}.")
        params[tech][name] = value
    return params


def need(params: dict[str, dict[str, float | None]], tech: str, name: str, why: str) -> float:
    """A value the chain cannot do without.

    Raises:
        ValueError: it is not stated; the message names it, its unit and where to enter it.
    """
    value = params[tech][name]
    if value is None:
        p, label = PARAMETERS[tech]["parameters"][name], PARAMETERS[tech]["label"]
        raise ValueError(f"State {label}: {p['label'].lower()} ({tech}.{name}, {p['unit']}) under Technology values: {why}. There is no default.")
    return value


def form_entries(when: dict[str, dict[str, list[Any]]]) -> list[dict[str, Any]]:
    """The values for the form: key, label, unit, what a blank one means, and ``when`` they matter (``{technology: {field: [values]}}``)."""
    return [{"key": f"{t}.{n}", "technology": body["label"], "when": when.get(t, {}), **{k: v for k, v in p.items() if k != "neutral"}}
            for t, body in PARAMETERS.items() for n, p in body["parameters"].items()]


def load_values(names: list[str] | None, currency_per_eur: float) -> dict[str, float]:
    """The values of the data file as ``params`` of a chain, for ``names`` (``None``: every technology); costs times ``currency_per_eur``.

    Raises:
        ValueError: a name that is no technology.
    """
    data = load_technologies()
    if unknown := sorted(set(names or []) - set(PARAMETERS)):
        raise ValueError(f"Unknown P2X technology {', '.join(unknown)}. Options: {', '.join(PARAMETERS)}.")
    out: dict[str, float] = {}
    for tech in names or PARAMETERS:
        group = (data["technologies"].get(tech) or {}).get("parameters") or {}
        if tech == EFUEL:
            K = data["constants"]
            group = {"lhv": K["efuel_lhv_kwh_per_kg"], "density": K["efuel_density_t_per_m3"]}
        for name, p in group.items():
            if name in PARAMETERS[tech]["parameters"]:
                out[f"{tech}.{name}"] = float(p["value"]) * (currency_per_eur if str(p.get("unit") or "").upper().startswith("EUR") else 1.0)
    return out


def catalogue() -> dict[str, Any]:
    """The data file for the API: every value with its unit, source and cost year. Nothing is applied by asking for it."""
    data = load_technologies()
    return {
        "schema": data["schema"], "title": data.get("title"), "file": str(technologies_path()), "basis": data["basis"], "sources": data["sources"],
        "constants": {k: {n: x for n, x in v.items() if n != "verified"} for k, v in data["constants"].items()},
        "technologies": {t: {**{k: v for k, v in body.items() if k != "parameters"},
                             "parameters": {n: {k: v for k, v in p.items() if k != "verified"} for n, p in body["parameters"].items()}}
                         for t, body in data["technologies"].items()},
    }


# ── conversions (every function states its units) ───────────────────────────────


def _annuity(discount_rate: float, lifetime_years: float) -> float:
    """The capital recovery factor (1/a); a parameter set may hold a lifetime of 0, which has none and reads as 1."""
    return 1.0 if float(lifetime_years) <= 0 else capital_recovery_factor(float(discount_rate), float(lifetime_years))


def overnight_equivalent(capex: float, fom_pct: float, lifetime_years: float, discount_rate: float) -> float:
    """Overnight cost that, annualised by the app, equals ``capex * (a + fom)`` per year.

    Args:
        capex: overnight cost per unit capacity (EUR/MW or EUR/MWh).
        fom_pct: fixed O&M, percent of ``capex`` per year.
        lifetime_years: asset lifetime (a).
        discount_rate: discount rate (1/a).

    Returns:
        ``K_eq`` in the same unit as ``capex`` (see the module docstring).
    """
    a = _annuity(discount_rate, lifetime_years)
    return float(capex) * (1.0 + (float(fom_pct) / 100.0) / a)


def fom_share(fom_pct: float, lifetime_years: float, discount_rate: float) -> float:
    """Fraction of the annual fixed charge that is FOM: ``f / (a + f)`` (dimensionless)."""
    a = _annuity(discount_rate, lifetime_years)
    f = float(fom_pct) / 100.0
    return f / (a + f)


def lhv_efficiency(specific_energy_kwh_per_kg: float, h2_lhv_kwh_per_kg: float) -> float:
    """Electrolyser LHV efficiency (per unit) from kWh_el per kg H2 and the H2 LHV (kWh/kg)."""
    return float(h2_lhv_kwh_per_kg) / float(specific_energy_kwh_per_kg)


def kg_to_mwh(kg: float, lhv_kwh_per_kg: float) -> float:
    """Mass (kg) to energy (MWh, LHV)."""
    return float(kg) * float(lhv_kwh_per_kg) / 1000.0


def mwh_to_kg(mwh: float, lhv_kwh_per_kg: float) -> float:
    """Energy (MWh, LHV) to mass (kg)."""
    return float(mwh) * 1000.0 / float(lhv_kwh_per_kg)
