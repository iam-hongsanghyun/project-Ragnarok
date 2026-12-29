"""Fuel & commodity prices → carrier fuel cost (``fuel_cost_thermal``).

Turns a fuel-price snapshot (the numbers a user reads off a futures screen or a
market report) into per-carrier **thermal** fuel costs on the ``carriers`` sheet,
doing the unit conversion so users stop hand-typing €/MWh from $/MMBtu, $/tonne
and $/bbl. Each enabled fuel lands as one carrier row with ``fuel_cost_thermal``
(currency/MWh thermal) plus the raw price / unit / conversion for provenance.
Nothing here (and nothing in the merge step) writes a generator ``marginal_cost``:
``fuel_cost_thermal`` is an INPUT of the fuel-costs module (``backend/market/market/fuel``),
which at run time sets each unit's marginal cost to ``fuel / efficiency + VOM`` (a
constant series; a ``RAGNAROK_FuelPrices`` column for the carrier supersedes it); a
carbon price (currency/tCO₂) is carried through for the run's carbon setting.

Not a network fetch — the prices are user inputs (the TODO's "user's own futures
snapshot" source), converted deterministically. Carbon is the carbon-pricing
module's objective term and is never part of the fuel cost.

Conversions (thermal energy content):
    gas      $/MMBtu × 3.41214 MMBtu/MWh  (units of energy, no fuel property)
    coal, oil, biomass   $/tonne or $/bbl ÷ the energy content the user states
    uranium  entered directly as currency/MWh thermal
"""
from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

from backend.app.hook_registry.table import use
from backend.tools.data.context import ImportContext
from backend.tools.data.entries import number, pairs, require
from backend.tools.data.protocol import (
    ConvertOptions,
    Database,
    DatabaseMeta,
    FetchResult,
    Filter,
    PreviewSummary,
    Provenance,
    Region,
    WorkbookFragment,
)

native_unit = use("units.native_unit")
to_thermal = use("units.to_thermal")

#: filter id -> carrier. Units and conversions: :mod:`backend.app.units.fuel`.
_CARRIER_OF = {"gas_price": "gas", "coal_price": "coal", "oil_price": "oil", "biomass_price": "biomass", "uranium_cost": "nuclear"}

#: Fuels sold by mass or volume: their price needs an energy content.
_BY_AMOUNT = {"coal": "tonne", "oil": "barrel", "biomass": "tonne"}

_CONTENT = "Energy content of your fuel (MWh thermal per {}). Needed with a price of it."


def convert_fuel_prices(filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Pure: filter values → carrier rows with thermal ``fuel_cost_thermal``.

    A fuel is included when it has a price; 0 and a price below 0 count as stated. ``<carrier>_content`` (MWh thermal per unit)
    is needed for a fuel sold by mass or volume. ``own_fuels`` adds any other carrier as
    ``name: price / MWh thermal per unit``.
    """
    rows: list[dict[str, Any]] = []
    for fid, carrier in _CARRIER_OF.items():
        raw = number(filters, fid, math.nan)
        if math.isnan(raw):
            continue
        unit = native_unit(carrier)
        content = number(filters, f"{carrier}_content", math.nan)
        if math.isnan(content) and carrier in _BY_AMOUNT:
            require(META, filters, f"{carrier}_content", why=f"A price of {carrier} per {_BY_AMOUNT[carrier]} says nothing about its energy.")
        rows.append({
            "name": carrier,
            # NOT a PyPSA carriers attribute: an input of the fuel-costs module, which turns it
            # into each unit's ``marginal_cost = fuel_cost_thermal / efficiency + VOM`` at run time.
            "fuel_cost_thermal": round(to_thermal(carrier, raw, unit, None if math.isnan(content) else content), 4),
            "fuel_cost_basis": "thermal (currency/MWh_th)",
            "raw_price": raw,
            "raw_unit": f"currency/{unit}",
            "source": "Fuel price snapshot",
        })
    for name, said in pairs(filters, "own_fuels", ":").items():
        price, _, content_text = said.partition("/")
        entry = {"price": price, "content": content_text or 1.0}
        raw = number(entry, "price", math.nan)
        content = number(entry, "content", 1.0)
        if name in {r["name"] for r in rows}:
            raise ValueError(f"{name} has two prices: its own field and the list of other fuels.")
        rows.append({
            "name": name, "fuel_cost_thermal": round(to_thermal(name, raw, "unit", content), 4), "fuel_cost_basis": "thermal (currency/MWh_th)",
            "raw_price": raw, "raw_unit": f"currency/unit of {content:g} MWh_th", "source": "Fuel price snapshot",
        })
    return rows


META = DatabaseMeta(
    id="fuel_prices",
    name="Fuel & commodity prices → carrier fuel cost",
    short_name="Fuel prices",
    source_id="fuel_prices",
    source_label="Fuel price snapshot",
    category="prices",
    subcategory="Fuel & carbon",
    license="User input",
    homepage="",
    version_hint="snapshot",
    description=(
        "Enter current or forward fuel prices in their native units (gas currency/MMBtu, "
        "coal & biomass currency/tonne, oil currency/bbl, nuclear directly in currency/MWh thermal). "
        "They're converted to per-MWh thermal fuel costs and kept on the carriers "
        "sheet (fuel_cost_thermal); no generator row is changed. At run time the "
        "fuel-costs module sets each unit's marginal cost to fuel cost / efficiency "
        "+ variable O&M (a unit with no stated efficiency is refused). A carbon price "
        "(currency/tCO₂) is carried through for the run's carbon setting."
    ),
    targets=["carriers"],
    country_coverage="global",  # prices aren't country-specific here
    requires_secrets=[],
    filters=[
        Filter(id="gas_price", label="Natural gas", kind="number",
               step=0.5, unit="currency/MMBtu", description="Gas price. An empty field leaves the fuel out."),
        Filter(id="coal_price", label="Coal", kind="number",
               step=5, unit="currency/tonne", description="Hard-coal price (currency/tonne)."),
        Filter(id="oil_price", label="Oil", kind="number",
               step=5, unit="currency/bbl", description="Crude oil price (currency/barrel)."),
        Filter(id="biomass_price", label="Biomass", kind="number",
               step=5, unit="currency/tonne", description="Wood-pellet price (currency/tonne)."),
        Filter(id="uranium_cost", label="Nuclear fuel", kind="number",
               step=0.5, unit="currency/MWh_th", description="Nuclear fuel cost, entered directly."),
        Filter(id="gas_content", label="Energy content of gas", kind="number", default=None, step=0.001, unit="MWh/MMBtu",
               description="MWh thermal per MMBtu of your price. Empty: 1 / 3.412142, the size of the unit."),
        Filter(id="coal_content", label="Energy content of coal", kind="number", default=None, step=0.1, unit="MWh/tonne",
               description=_CONTENT.format("tonne")),
        Filter(id="oil_content", label="Energy content of oil", kind="number", default=None, step=0.1, unit="MWh/bbl",
               description=_CONTENT.format("barrel")),
        Filter(id="biomass_content", label="Energy content of biomass", kind="number", default=None, step=0.1, unit="MWh/tonne",
               description=_CONTENT.format("tonne")),
        Filter(id="own_fuels", label="Other fuels", kind="text", default="",
               description="Carrier: price / MWh thermal per unit, such as lignite: 25 / 2.8, hydrogen: 3000 / 33.33. Without the second number the price is per MWh thermal."),
        Filter(id="carbon_price", label="Carbon price", kind="number",
               step=5, unit="currency/tCO₂",
               description="Carried through for the run's carbon setting (informational here)."),
    ],
)


class FuelPrices:
    meta = META

    async def fetch(self, region: Region, filters: dict[str, Any], ctx: ImportContext) -> FetchResult:
        # No network — the snapshot is user input; convert deterministically.
        carriers = convert_fuel_prices(filters)
        carbon = number(filters, "carbon_price", 0.0)
        return FetchResult(META.id, region, dict(filters),
                           {"carriers": carriers, "carbon_price": carbon})

    def preview(self, result: FetchResult) -> PreviewSummary:
        carriers = result.payload["carriers"]
        carbon = result.payload["carbon_price"]
        notes = [
            f"{c['name']}: {c['raw_price']} {c['raw_unit']} → {c['fuel_cost_thermal']} /MWh thermal"
            for c in carriers
        ]
        if carbon:
            notes.append(f"Carbon price {carbon} /tCO₂ (set it as the run carbon price).")
        if not carriers:
            notes.append("No fuel prices entered — set at least one.")
        return PreviewSummary(
            counts={"carriers": len(carriers)},
            samples={"carriers": carriers},
            notes=notes,
        )

    def to_sheets(self, result: FetchResult, options: ConvertOptions) -> WorkbookFragment:
        frag = WorkbookFragment()
        ts = datetime.now(UTC).isoformat(timespec="seconds")
        carriers = result.payload["carriers"]
        if carriers:
            frag.sheets["carriers"] = carriers
        row_counts = {s: len(r) for s, r in frag.sheets.items()}
        frag.provenance = Provenance(
            META.id, result.region.country_iso, result.region.country_name,
            json.dumps(result.filters, sort_keys=True, default=str),
            json.dumps(options.__dict__, sort_keys=True, default=str),
            ts, json.dumps(row_counts, sort_keys=True),
        )
        return frag


def build() -> Database:
    return FuelPrices()
