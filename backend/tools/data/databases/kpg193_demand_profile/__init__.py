"""KPG193 and KPG193 BPESD11: hourly demand per bus (loads-p_set / loads-q_set).

One of the four datasets of each source (see ``kpg193``). Reads one demand CSV per day of the chosen window and
emits the time series of the network's loads (``load_<bus>``).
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
    _build_load_profile,
    _resolve_profile_window,
    dataset_meta,
    fetch_days,
    provenance,
    window_notes,
)


class Kpg193DemandProfile:
    def __init__(self, source: Source) -> None:
        self.source = source
        self.meta = dataset_meta(
            source,
            "demand_profile",
            name="hourly demand profile (per bus)",
            short_name="Demand profile",
            category="demand",
            subcategory="Hourly profiles",
            description=(
                "Hourly electricity demand per bus as loads-p_set (active, MW) and loads-q_set (reactive, MVAr), "
                "one column per load of the network (load_<bus>). Choose the start and the number of days."
            ),
            targets=["loads-p_set", "loads-q_set"],
            filters=[source.edition_filter, *source.filters_for_profiles()],
            depends_on=("network",),
        )

    async def fetch(
        self, region: Region, filters: dict[str, Any], ctx: ImportContext
    ) -> FetchResult:
        edition = self.source.resolve(filters)
        window = _resolve_profile_window(filters, edition)
        texts = await fetch_days(ctx, edition, "demand", window)
        p_set_rows, q_set_rows, snapshots = _build_load_profile(window, texts, edition.calendar_year)

        sheets: dict[str, list[dict[str, Any]]] = {}
        if p_set_rows:
            sheets["loads-p_set"] = p_set_rows
        if any(len(r) > 1 for r in q_set_rows):
            sheets["loads-q_set"] = q_set_rows
        payload = {
            "edition": edition.label,
            "sheets": sheets,
            "snapshots": snapshots,
            "notes": window_notes(filters, edition, window),
            "counts": {
                "snapshots": len(snapshots),
                "load_series": max((len(r) - 1 for r in p_set_rows), default=0),
            },
        }
        return FetchResult(self.meta.id, region, dict(filters), payload)

    def preview(self, result: FetchResult) -> PreviewSummary:
        counts = result.payload["counts"]
        snaps = result.payload["snapshots"]
        span = f"{snaps[0]} → {snaps[-1]}" if snaps else "—"
        note = (
            f"{self.source.name} {result.payload['edition']} demand: "
            f"{counts['snapshots']} hourly snapshots ({span}), "
            f"{counts['load_series']} bus-load series."
        )
        return PreviewSummary(
            counts=counts,
            samples={"hours": [
                {"snapshot": r["snapshot"],
                 "load_1": r.get("load_1"), "load_2": r.get("load_2")}
                for r in result.payload["sheets"].get("loads-p_set", [])[:24]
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
    return Kpg193DemandProfile(KPG193)


def build_bpesd11() -> Database:
    return Kpg193DemandProfile(BPESD11)
