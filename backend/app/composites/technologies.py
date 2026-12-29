"""The technology values of the plant types: which ones there are, what a blank one means, and the data file a user may load.

A plant is built from the values the user states and from nothing else (:func:`resolve_parameters`). A blank value has its neutral meaning: efficiency 1, no
end of life, no minimum load, no ramp limit, no start-up cost. A cost and a price have none: the builder refuses the plant where it needs one
(:func:`require`), and leaves the column out where it does not.

``technologies.json`` holds example values with their sources. No calculation reads it. :func:`load_values` returns them as inputs of a plant when the user
asks for them, so they stand in the plant's fields, where they are seen and edited. ``RAGNAROK_PLANTS_TECHNOLOGIES_FILE`` names another file of the same schema.

The heating values below are properties of the pure gases and part of the formulas.
"""

from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

BUNDLED_FILE = Path(__file__).with_name("technologies.json")
ENV_FILE = "RAGNAROK_PLANTS_TECHNOLOGIES_FILE"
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


def technologies_path() -> Path:
    """The data file in use: ``RAGNAROK_PLANTS_TECHNOLOGIES_FILE`` or the bundled one."""
    named = os.environ.get(ENV_FILE, "").strip()
    return Path(named).expanduser() if named else BUNDLED_FILE


@lru_cache(maxsize=4)
def _load(path: str, stamp: float) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("schema") != 1 or "technologies" not in data or "fuels" not in data:
        raise ValueError(f"{path}: not a plant technologies file (schema 1 with technologies and fuels expected).")
    return data


def load() -> dict[str, Any]:
    """The parsed data file (cached per path and modification time). Only the explicit load reads it."""
    path = technologies_path()
    return _load(str(path), path.stat().st_mtime)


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


def is_money(unit: Any) -> bool:
    """Whether a unit of the data file is a price or a cost (they are in EUR)."""
    return str(unit or "").upper().startswith("EUR")


def eur_rate(currency_code: str, stated: float | None) -> float:
    """Project currency for 1 EUR, for the costs of a data file, which are in EUR.

    Raises:
        ValueError: the project is in another currency and no rate is given, or the rate is not above 0.
    """
    if stated is None:
        if currency_code == "EUR":
            return 1.0
        raise ValueError(f"The costs of the technology data are in EUR and the project is in {currency_code}: state currency_per_eur ({currency_code} for 1 EUR).")
    if not math.isfinite(stated) or stated <= 0:
        raise ValueError(f"currency_per_eur must be above 0, got {stated!r}.")
    return float(stated)


def load_values(names: list[str], currency_per_eur: float) -> dict[str, Any]:
    """The values of the data file for ``names`` as inputs of a plant: ``{field: value, "params": {"ccgt.capex": value}}``.

    Args:
        names: technologies of the file (``ccgt``, ``bess``, ``fuels``).
        currency_per_eur: project currency for 1 EUR; the costs and prices of the file are multiplied by it.

    Raises:
        ValueError: a technology the file does not have.
    """
    data = load()
    out: dict[str, Any] = {"params": {}}
    for tech in names:
        group = data["fuels"] if tech == FUELS else (data["technologies"].get(tech) or {}).get("parameters")
        if group is None or tech not in PARAMETERS:
            raise ValueError(f"The technology data has no {tech!r}; it has {', '.join(sorted(set(PARAMETERS) & {FUELS, *data['technologies']}))}.")
        for name, p in group.items():
            if name not in PARAMETERS[tech]:
                continue
            value = float(p["value"]) * (currency_per_eur if is_money(p.get("unit")) else 1.0)
            if name in OWN_FIELDS:
                out[OWN_FIELDS[name]] = value
            else:
                out["params"][f"{tech}.{name}"] = value
    return out


def catalogue() -> dict[str, Any]:
    """The data file for the API: every value with its unit, source and cost year. Nothing is applied by asking for it."""
    data = load()

    def entries(group: dict[str, Any]) -> dict[str, Any]:
        return {n: {k: v for k, v in p.items() if k != "verified"} for n, p in group.items()}

    return {
        "schema": data["schema"], "title": data.get("title"), "file": str(technologies_path()), "basis": data["basis"],
        "sources": data["sources"], "constants": data["constants"], "fuels": entries(data["fuels"]),
        "technologies": {t: {**{k: v for k, v in body.items() if k != "parameters"}, "parameters": entries(body["parameters"])}
                         for t, body in data["technologies"].items()},
    }
