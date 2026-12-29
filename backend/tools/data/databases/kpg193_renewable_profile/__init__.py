"""KPG193 and KPG193 BPESD11: hourly availability of solar, wind and hydro per bus (generators-p_max_pu).

One of the four datasets of each source (see ``kpg193``). A series is only attached to a generator that exists, so
this importer also reads the capacity files of the same edition (``gen_<carrier>_<bus>``).
"""
from __future__ import annotations

from typing import Any

from backend.tools.data.context import ImportContext
from backend.tools.data.protocol import (
    ConvertOptions,
    Database,
    FetchResult,
    PreviewSummary,
    Region,
    WorkbookFragment,
)

from ..kpg193.family import (
    BPESD11,
    KPG193,
    Source,
    _build_renewable_profile,
    _resolve_profile_window,
    dataset_meta,
    fetch_days,
    fetch_fleet,
    provenance,
    window_notes,
)


class Kpg193RenewableProfile:
    def __init__(self, source: Source) -> None:
        self.source = source
        self.meta = dataset_meta(
            source,
            "renewable_profile",
            name="hourly renewable availability (per bus)",
            short_name="Renewable profile",
            category="generation",
            subcategory="Hourly profiles",
            description=(
                "Hourly solar, wind and hydro availability per bus (0-1) as generators-p_max_pu, for the generators "
                "of the renewable-capacity dataset (gen_<carrier>_<bus>). Choose the start and the number of days."
            ),
            targets=["generators-p_max_pu"],
            filters=[source.edition_filter, *source.filters_for_profiles()],
            depends_on=("renewable_capacity",),
        )

    async def fetch(
        self, region: Region, filters: dict[str, Any], ctx: ImportContext
    ) -> FetchResult:
        edition = self.source.resolve(filters)
        window = _resolve_profile_window(filters, edition)
        fleet = await fetch_fleet(ctx, edition)
        texts = await fetch_days(ctx, edition, "renewables", window)
        p_max_pu_rows, snapshots = _build_renewable_profile(
            window, texts, {g["name"] for g in fleet.generators}, edition.calendar_year
        )

        sheets: dict[str, list[dict[str, Any]]] = {}
        if any(len(r) > 1 for r in p_max_pu_rows):
            sheets["generators-p_max_pu"] = p_max_pu_rows
        payload = {
            "edition": edition.label,
            "capacity_year": edition.capacity_year,
            "sheets": sheets,
            "snapshots": snapshots,
            "notes": window_notes(filters, edition, window),
            "counts": {
                "snapshots": len(snapshots),
                "renewable_series": max((len(r) - 1 for r in p_max_pu_rows), default=0),
            },
        }
        return FetchResult(self.meta.id, region, dict(filters), payload)

    def preview(self, result: FetchResult) -> PreviewSummary:
        counts = result.payload["counts"]
        snaps = result.payload["snapshots"]
        span = f"{snaps[0]} → {snaps[-1]}" if snaps else "—"
        note = (
            f"{self.source.name} {result.payload['edition']} renewable profile "
            f"({result.payload['capacity_year']} fleet): "
            f"{counts['snapshots']} hourly snapshots ({span}), "
            f"{counts['renewable_series']} generator series."
        )
        return PreviewSummary(
            counts=counts,
            samples={"hours": [
                {"snapshot": r["snapshot"],
                 "gen_solar_1": r.get("gen_solar_1"),
                 "gen_wind_1": r.get("gen_wind_1")}
                for r in result.payload["sheets"].get("generators-p_max_pu", [])[:24]
            ]},
            notes=[note, *result.payload["notes"]],
        )

    def to_sheets(
        self, result: FetchResult, options: ConvertOptions
    ) -> WorkbookFragment:
        frag = WorkbookFragment()
        frag.sheets = result.payload["sheets"]
        if result.payload["snapshots"]:
            frag.snapshots = list(result.payload["snapshots"])
        frag.provenance = provenance(result)
        return frag


def build() -> Database:
    return Kpg193RenewableProfile(KPG193)


def build_bpesd11() -> Database:
    return Kpg193RenewableProfile(BPESD11)
