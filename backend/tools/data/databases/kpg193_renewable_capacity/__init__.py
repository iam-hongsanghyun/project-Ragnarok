"""KPG193 and KPG193 BPESD11: solar, wind and hydro capacity per bus, and pumped storage.

One of the four datasets of each source (see ``kpg193``). Emits PyPSA Generator rows
(``gen_<carrier>_<bus>``) and, from v2.0.0 on, one storage unit per pumped-storage unit (``psh_<unit>``).
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from backend.tools.data.context import ImportContext
from backend.tools.data.protocol import (
    ConvertOptions,
    Database,
    FetchResult,
    Filter,
    PreviewSummary,
    Region,
    WorkbookFragment,
)

from ..kpg193.family import (
    BPESD11,
    KPG193,
    Source,
    dataset_meta,
    fetch_fleet,
    provenance,
)


class Kpg193RenewableCapacity:
    def __init__(self, source: Source) -> None:
        self.source = source
        self.meta = dataset_meta(
            source,
            "renewable_capacity",
            name="renewable and pumped-storage capacity (per bus)",
            short_name="Renewable capacity",
            category="generation",
            subcategory="Renewable capacity",
            description=(
                "Solar, wind and hydro capacity per bus as generators (gen_<carrier>_<bus>) on the network's buses, "
                "beside the thermal units. The yearly datasets also have pumped storage: storage units with turbine "
                "and pump power, round-trip efficiency and energy."
            ),
            targets=["generators", "storage_units", "carriers"],
            filters=[
                source.edition_filter,
                Filter(id="storage_losses", label="Pumped-storage losses", kind="select",
                       options=[{"value": "pump", "label": "All on pumping"}, {"value": "both", "label": "Half each way"}],
                       description="The source states one round-trip efficiency. Needed for the datasets that have pumped storage (not v1.5)."),
            ],
            depends_on=("network",),
        )

    async def fetch(
        self, region: Region, filters: dict[str, Any], ctx: ImportContext
    ) -> FetchResult:
        edition = self.source.resolve(filters)
        if edition.operating_point_case:
            self.source.refuse_empty(filters, *(f for f in self.meta.filters if f.id == "storage_losses"))
            if filters["storage_losses"] not in ("pump", "both"):
                raise ValueError(f"storage_losses: {filters['storage_losses']!r} is not a choice; pump or both.")
        fleet = await fetch_fleet(ctx, edition, filters.get("storage_losses"))
        by_carrier = Counter(r["carrier"] for r in (*fleet.generators, *fleet.storage_units))
        sheets: dict[str, list[dict[str, Any]]] = {
            "carriers": [{"name": c} for c in sorted(by_carrier)],
            "generators": fleet.generators,
        }
        if fleet.storage_units:
            sheets["storage_units"] = fleet.storage_units
        payload = {
            "edition": edition.label,
            "capacity_year": edition.capacity_year,
            "sheets": sheets,
            "notes": fleet.notes,
            "by_carrier": dict(by_carrier),
        }
        return FetchResult(self.meta.id, region, dict(filters), payload)

    def preview(self, result: FetchResult) -> PreviewSummary:
        sheets = result.payload["sheets"]
        counts = {k: len(sheets[k]) for k in ("generators", "storage_units") if k in sheets}
        storage = f" and {counts['storage_units']} pumped-storage units" if "storage_units" in counts else ""
        note = (
            f"{self.source.name} {result.payload['edition']} renewables "
            f"{result.payload['capacity_year']}: {counts['generators']} generators{storage}, "
            f"{len(result.payload['by_carrier'])} carriers."
        )
        return PreviewSummary(
            counts=counts | {f"carrier:{c}": n for c, n in result.payload["by_carrier"].items()},
            samples={"generators": [
                {k: g.get(k) for k in ("name", "bus", "carrier", "p_nom")} for g in sheets["generators"][:10]
            ]},
            notes=[note, *result.payload["notes"]],
        )

    def to_sheets(
        self, result: FetchResult, options: ConvertOptions
    ) -> WorkbookFragment:
        frag = WorkbookFragment()
        frag.sheets = result.payload["sheets"]
        frag.provenance = provenance(result)
        return frag


def build() -> Database:
    return Kpg193RenewableCapacity(KPG193)


def build_bpesd11() -> Database:
    return Kpg193RenewableCapacity(BPESD11)
