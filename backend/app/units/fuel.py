"""Fuel prices from the unit a fuel is traded in to currency per MWh of thermal energy.

A price per MMBtu needs only the definition of the unit (3.412142 MMBtu/MWh). A tonne or a barrel holds what the user's fuel holds:
its energy content is an input, and Ragnarok has no value of its own for it.
"""
from __future__ import annotations

MMBTU_PER_MWH = 3.412142
#: carrier -> unit its price is quoted in
_FUELS: dict[str, str] = {"gas": "MMBtu", "coal": "tonne", "oil": "bbl", "biomass": "tonne", "nuclear": "MWh_th"}


def native_unit(carrier: str) -> str | None:
    """The physical unit a carrier's price is quoted in (``MMBtu``, ``tonne``, ``bbl``, ``MWh_th``), ``None`` when there is
    no conversion for it. Currency is not part of it (``$/MMBtu`` and ``EUR/MMBtu`` are both ``MMBtu``)."""
    return _FUELS.get(carrier)


def to_thermal(carrier: str, value: float, unit: str, content: float | None = None) -> float:
    """``value`` (currency per ``unit``) as currency/MWh_thermal.

    ``unit`` is ``MWh_th`` (no conversion) or the carrier's :func:`native_unit`. Raises ``ValueError`` with the valid
    choices otherwise. ``content`` is the energy of one unit of this fuel (MWh_thermal per unit); a price per tonne or barrel needs it.

    Algorithm:
        $$ p_{th} = p_{native} \\cdot k_c \\quad\\text{or}\\quad p_{th} = p_{native} / e $$

        ASCII: ``p_th = p_native * k`` for a price per MMBtu (k = 3.412142 MMBtu/MWh), ``p_th = p_native / e`` with the stated
        ``content`` e (MWh/unit). ``p`` in currency per unit, ``p_th`` in currency/MWh_thermal.
    """
    if content is not None:
        if not content > 0:
            raise ValueError(f"The energy content of {carrier} is above 0 MWh per {unit}, not {content:g}.")
        return float(value) / content
    if unit == "MWh_th":
        return float(value)
    native = native_unit(carrier)
    if native == unit:
        if unit == "MMBtu":
            return float(value) * MMBTU_PER_MWH
        raise ValueError(f"The price of {carrier} is per {unit}: enter how many MWh of heat one {unit} holds (carriers sheet, fuel_unit = {unit} and "
                         f"fuel_unit_mwh = the MWh per {unit}), or state the price per MWh_th.")
    options = f"MWh_th or {native}" if native and native != "MWh_th" else "MWh_th"
    known = ", ".join(f"{name} ({quoted})" for name, quoted in _FUELS.items())
    raise ValueError(f"unit {unit!r} is not valid for carrier {carrier!r}; valid: {options}. Carriers with a native unit: {known}.")
