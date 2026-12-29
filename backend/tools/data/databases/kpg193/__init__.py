"""KPG193 and KPG193 BPESD11: the network of the 193-bus reference grid of the Republic of Korea.

First of four datasets per source (siblings: ``kpg193_renewable_capacity``, ``kpg193_demand_profile``,
``kpg193_renewable_profile``). Each is registered twice, once for KPG193 (v2.0.0 by year, and v1.5) and once for
KPG193 BPESD11 (planned networks by year). Where the files are and what they mean is in :mod:`.family`.
"""
from __future__ import annotations

from typing import Any

from backend.tools.data.context import ImportContext
from backend.tools.data.entries import check, number, pairs
from backend.tools.data.protocol import (
    ConvertOptions,
    Database,
    DatabaseMeta,
    FetchResult,
    Filter,
    PreviewSummary,
    Region,
    WorkbookFragment,
)

from .family import (
    BPESD11,
    BRANCH_COLUMNS,
    BUS_COLUMNS,
    DCLINE_COLUMNS,
    GEN_COLUMNS,
    GENCOST_COLUMNS,
    GENTHERMAL_COLUMNS,
    KPG193,
    Source,
    _build_buses,
    _build_lines,
    _build_links,
    _build_loads,
    _build_thermal_generators,
    _build_transformers,
    _csv_rows,
    _enrich_branches,
    _first_hour_demand,
    _in_service_generators,
    _num,
    _parse_bus_location,
    _set_line_lengths,
    dataset_meta,
    extract_block_lines,
    extract_scalar,
    fetch_text,
    parse_matrix,
    provenance,
)

DC_LINKS_FILTER = Filter(
    id="include_dc_links",
    label="Include HVDC links",
    kind="toggle",
    default=True,
    description=(
        "Convert mpc.dcline rows into PyPSA Link rows. p_min_pu = "
        "Pmin/Pmax (negative -> bidirectional). Efficiency = 1 - loss1 "
        "(the piecewise-linear loss-per-MW term)."
    ),
)

COST_FILTERS = [
    Filter(id="cost_factor", label="Currency factor", kind="number", step=0.01, required=True,
           description="Your currency per unit of the source's costs (1000 KRW): marginal, start-up and shut-down costs are multiplied by it."),
    Filter(id="quadratic_costs", label="Quadratic cost term", kind="toggle", default=False,
           description="Also writes c2 of the case as marginal_cost_quadratic. The problem becomes quadratic, which HiGHS does not solve together with commitment."),
    Filter(id="committable", label="Unit commitment", kind="toggle", default=False,
           description="On: the units have an on/off decision (mixed-integer run). Off: the units have no on/off decision, so the run is a linear problem."),
    Filter(id="co2_factors", label="CO2 by carrier (t/MWh thermal)", kind="text", default="",
           description="Carrier = factor, such as coal = 0.34, gas = 0.2. The source has none; without them the carriers have no emissions."),
]

_DESCRIPTION = (
    "The transmission network from the yearly MATPOWER case: 193 buses, AC circuits, HVDC links, "
    "coal, gas and nuclear units with cost and commitment parameters, and a load per bus. Renewable, hydro and "
    "pumped-storage capacities and the hourly demand / renewable profiles are separate datasets of this source."
)


def network_meta(source: Source) -> DatabaseMeta:
    return dataset_meta(
        source,
        "network",
        name="network",
        short_name="Network",
        category="transmission",
        subcategory="Reference network",
        description=_DESCRIPTION,
        targets=["buses", "generators", "lines", "transformers", "links", "loads", "carriers"],
        filters=[source.edition_filter, DC_LINKS_FILTER, *COST_FILTERS],
    )


class Kpg193Network:
    def __init__(self, source: Source) -> None:
        self.source = source
        self.meta = network_meta(source)

    async def fetch(
        self, region: Region, filters: dict[str, Any], ctx: ImportContext
    ) -> FetchResult:
        edition = self.source.resolve(filters)
        check(self.meta, filters)
        name = edition.source
        case = await fetch_text(ctx, edition, "case")
        locations = _parse_bus_location(await fetch_text(ctx, edition, "buses"))

        def block(key: str, columns: list[str], comment: str) -> list[dict[str, Any]]:
            return parse_matrix(extract_block_lines(case, key), columns, comment)

        base_mva = float(extract_scalar(case, "baseMVA"))
        bus_rows = block("bus", BUS_COLUMNS, "bus_comment")
        gen_rows = block("gen", GEN_COLUMNS, "gen_fuel")
        branch_rows = block("branch", BRANCH_COLUMNS, "branch_comment")
        dcline_rows = (
            block("dcline", DCLINE_COLUMNS, "dcline_comment")
            if filters.get("include_dc_links") is not False
            else []
        )

        buses = _build_buses(bus_rows, locations, name)
        generators = _build_thermal_generators(
            gen_rows,
            block("gencost", GENCOST_COLUMNS, "gencost_fuel"),
            block("genthermal", GENTHERMAL_COLUMNS, "genthermal_fuel"),
            name,
            filters,
        )
        branches = _enrich_branches(branch_rows, buses, base_mva)
        lines = _build_lines(branches, name)
        transformers = _build_transformers(branches, name)
        links = _build_links(dcline_rows, name)

        notes: list[str] = []
        if edition.operating_point_case:
            demand = _first_hour_demand(await fetch_text(ctx, edition, "demand", 1))
            loads = _build_loads(bus_rows, demand, name)
            units = (
                _csv_rows(await fetch_text(ctx, edition, "generators"))
                if "generators" in edition.paths
                else None
            )
            generators = _in_service_generators(generators, units, name)
            line_rows = (
                _csv_rows(await fetch_text(ctx, edition, "lines")) if "lines" in edition.paths else None
            )
            _set_line_lengths(branch_rows, lines, line_rows, name)
            net, gross = (sum(_num(b.get("Pd")) for b in bus_rows), sum(load["p_set"] for load in loads))
            notes.append(
                f"Loads are the demand profile of 1 January {edition.calendar_year}, hour 1 ({gross:,.0f} MW). The case "
                f"states net loads for that hour ({net:,.0f} MW, after local generation), which would "
                "count renewables, hydro and pumped storage twice."
            )
            idle = len(gen_rows) - len(generators)
            notes.append(
                "All units with capacity are in service; the case's status only says which ones ran in that hour."
                + (f" Generator rows without capacity, left out: {idle}." if idle else "")
            )
            notes.append(
                "Marginal costs are the linear cost term, in 1000 KRW/MWh as the generator metadata states; start-up "
                "costs are taken in 1000 KRW per start, the source states no unit for them."
            )
            notes.append(f"In the source but not imported: {edition.left_out}.")
        else:
            loads = _build_loads(bus_rows)
            stopped = {f"gen_{i + 1}" for i, g in enumerate(gen_rows) if _num(g.get("status")) == 0}
            generators = [{**g, "active": False} if g["name"] in stopped else g for g in _in_service_generators(generators, None, name)]
            if n := sum(g["name"] in stopped for g in generators):
                notes.append(f"{n} unit(s) are out of service in the case (status 0): active is false.")

        # Renewable carriers come with the renewable-capacity dataset.
        carriers = {"AC", "load", *(g["carrier"] for g in generators if g["carrier"])}
        if links:
            carriers.add("DC")

        said = pairs(filters, "co2_factors")
        co2 = {c: number(said, c, 0.0) for c in said}
        if absent := sorted(co2.keys() - carriers):
            raise ValueError(f"co2_factors: the network has no carrier {', '.join(absent)}; it has {', '.join(sorted(carriers))}.")
        if not co2:
            notes.append("The carriers have no CO2 factor: the source states none.")
        if (factor := number(filters, "cost_factor", 1.0)) != 1:
            notes.append(f"Costs are multiplied by {factor:g}.")

        sheets: dict[str, list[dict[str, Any]]] = {
            "carriers": [{"name": c, **({"co2_emissions": co2[c]} if c in co2 else {})} for c in sorted(carriers)],
            "buses": buses,
            "loads": loads,
            "generators": generators,
            "lines": lines,
        }
        if transformers:
            sheets["transformers"] = transformers
        if links:
            sheets["links"] = links

        payload = {
            "edition": edition.label,
            "sheets": sheets,
            "notes": notes,
            "base_mva": base_mva,
        }
        return FetchResult(self.meta.id, region, dict(filters), payload)

    def preview(self, result: FetchResult) -> PreviewSummary:
        sheets = result.payload["sheets"]
        counts = {
            sheet: len(sheets.get(sheet, []))
            for sheet in ("buses", "loads", "generators", "lines", "transformers", "links")
        }
        links_note = f", {counts['links']} HVDC links" if counts["links"] else ""
        summary = (
            f"{self.source.name} {result.payload['edition']} network: {counts['buses']} buses, "
            f"{counts['lines']} lines, {counts['transformers']} transformers, "
            f"{counts['generators']} thermal generators"
            f"{links_note}."
        )
        # Overlay: bus points AND the lines / transformers / links drawn as
        # segments between their endpoint buses, so the user sees the actual
        # grid. KPG193 branches carry no geometry — only bus0/bus1 — so we
        # connect the bus coordinates with straight segments.
        coord: dict[str, tuple[float, float]] = {}
        for b in sheets.get("buses", []):
            x = b.get("x")
            y = b.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                coord[str(b.get("name"))] = (float(x), float(y))

        features: list[dict[str, Any]] = []

        def _segments(rows: list[dict[str, Any]], kind: str) -> None:
            for r in rows:
                a = coord.get(str(r.get("bus0")))
                b = coord.get(str(r.get("bus1")))
                if a is None or b is None:
                    continue
                features.append({
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [[a[0], a[1]], [b[0], b[1]]],
                    },
                    "properties": {
                        "kind": kind,
                        "name": str(r.get("name")),
                        "voltage_kv": _num(r.get("v_nom")),
                    },
                })

        _segments(sheets.get("lines", []), "line")
        _segments(sheets.get("transformers", []), "transformer")
        _segments(sheets.get("links", []), "link")

        for b in sheets.get("buses", []):
            x = b.get("x")
            y = b.get("y")
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                continue
            features.append({
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [float(x), float(y)],
                },
                "properties": {
                    "kind": "substation",
                    "name": str(
                        b.get("kpg193_name_en") or b.get("name")
                    ),
                    "voltages_kv": [_num(b.get("v_nom"))],
                },
            })
        overlay = {"type": "FeatureCollection", "features": features}

        return PreviewSummary(
            counts=counts,
            samples={
                "buses": [
                    {"name": b.get("name"), "v_nom": b.get("v_nom"), "name_en": b.get("kpg193_name_en")}
                    for b in sheets.get("buses", [])[:10]
                ],
                "generators": [
                    {k: g.get(k) for k in ("name", "bus", "carrier", "p_nom")}
                    for g in sheets.get("generators", [])[:10]
                ],
            },
            notes=[summary, f"baseMVA = {result.payload['base_mva']}", *result.payload["notes"]],
            overlay=overlay,
        )

    def to_sheets(
        self, result: FetchResult, options: ConvertOptions
    ) -> WorkbookFragment:
        frag = WorkbookFragment()
        frag.sheets = result.payload["sheets"]
        frag.provenance = provenance(result, base_mva=result.payload["base_mva"])
        return frag


def build() -> Database:
    return Kpg193Network(KPG193)


def build_bpesd11() -> Database:
    return Kpg193Network(BPESD11)
