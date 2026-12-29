"""Fuel prices from the unit a fuel is traded in to currency per MWh of thermal energy.

Energy content (documented constants):
    gas      3.412142 MMBtu/MWh
    coal     6.978 MWh/tonne   (hard coal, 25.12 GJ/t)
    oil      1.699 MWh/bbl     (6.117 GJ/bbl)
    biomass  4.900 MWh/tonne   (wood pellets, 17.6 GJ/t)
    nuclear  stated in MWh of thermal energy
"""
from __future__ import annotations

from collections.abc import Callable

MMBTU_PER_MWH = 3.412142
#: carrier -> (unit its price is quoted in, price per that unit -> currency/MWh_thermal)
_FUELS: dict[str, tuple[str, Callable[[float], float]]] = {
    "gas": ("MMBtu", lambda p: p * MMBTU_PER_MWH),
    "coal": ("tonne", lambda p: p / 6.978),
    "oil": ("bbl", lambda p: p / 1.699),
    "biomass": ("tonne", lambda p: p / 4.900),
    "nuclear": ("MWh_th", lambda p: p),
}


def native_unit(carrier: str) -> str | None:
    """The physical unit a carrier's price is quoted in (``MMBtu``, ``tonne``, ``bbl``, ``MWh_th``), ``None`` when there is
    no conversion for it. Currency is not part of it (``$/MMBtu`` and ``EUR/MMBtu`` are both ``MMBtu``)."""
    return _FUELS[carrier][0] if carrier in _FUELS else None


def to_thermal(carrier: str, value: float, unit: str, content: float | None = None) -> float:
    """``value`` (currency per ``unit``) as currency/MWh_thermal.

    ``unit`` is ``MWh_th`` (no conversion) or the carrier's :func:`native_unit`. Raises ``ValueError`` with the valid
    choices otherwise. ``content`` is the energy of one unit of this fuel (MWh_thermal per unit) in place of the constant.

    Algorithm:
        $$ p_{th} = p_{native} \\cdot k_c \\quad\\text{or}\\quad p_{th} = p_{native} / e_c $$

        ASCII: ``p_th = p_native * k`` for gas (k = 3.412142 MMBtu/MWh), ``p_th = p_native / e`` for coal / oil / biomass
        (e = 6.978 MWh/tonne, 1.699 MWh/bbl, 4.900 MWh/tonne). ``p`` in currency per unit, ``p_th`` in currency/MWh_thermal.
    """
    if content is not None:
        if not content > 0:
            raise ValueError(f"The energy content of {carrier} is above 0 MWh per {unit}, not {content:g}.")
        return float(value) / content
    if unit == "MWh_th":
        return float(value)
    native = native_unit(carrier)
    if native == unit:
        return float(_FUELS[carrier][1](float(value)))
    options = f"MWh_th or {native}" if native and native != "MWh_th" else "MWh_th"
    known = ", ".join(f"{name} ({quoted})" for name, (quoted, _) in _FUELS.items())
    raise ValueError(f"unit {unit!r} is not valid for carrier {carrier!r}; valid: {options}. Carriers with a native unit: {known}.")
