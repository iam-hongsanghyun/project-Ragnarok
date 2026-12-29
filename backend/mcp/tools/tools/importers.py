"""Import tools: external data sources, starter packs, profiles, PyPSA-Earth and the self-hosted hourly demand database (D2).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

The demand database is an offline snapshot (Open Power System Data EU load to 2020-09, EIA-930 US
balancing authorities, ENTSO-E where a token was used at refresh time) built by
``python -m backend.tools.data.demand_store.refresh``. All series are MW, UTC, hour-beginning.

* ``list_demand_db``   - read-only: what the snapshot holds (series, years, licences, definitions).
* ``get_demand_db_slice`` - read-only: one series for a year window (+ stats; values capped).
* ``import_demand_db`` - WRITE (gated): put a series into the working model as a Load + hourly
                         ``loads-p_set`` + snapshots, through the normal importer.
"""
from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _needs_confirm, _preview, get_client, mcp

_MAX_VALUES = 2000  # inline hourly values returned at most; stats always cover the full window


@mcp.tool(
    annotations=_RO,
    description=(
        "What the self-hosted hourly demand database holds: per series (key 'source/area', e.g. "
        "'opsd/DE', 'eia930/ERCO') the country, years, coverage, row count, retrieved date, licence and "
        "attribution, plus what each source measures. Units MW, time zone UTC, timestamps hour-beginning. "
        "Offline snapshot: refreshed with `python -m backend.tools.data.demand_store.refresh`, never by "
        "this tool. Empty 'slices' means no snapshot has been built yet."
    ),
)
async def list_demand_db() -> Any:
    return await get_client().demand_db_coverage()


@mcp.tool(
    annotations=_RO,
    description=(
        "Hourly load of one series from the self-hosted demand database for year_from..year_to (UTC years). "
        "The run setting limitDemandYears can limit the span. Give 'series' ('opsd/DE', see list_demand_db) or 'country' (ISO-3, picks the best national "
        "series). Returns stats over the full window (hours, TWh, peak/mean/min MW), the definition and licence, "
        "and up to max_values hourly values (default 2000; set 0 for stats only). MW, UTC, hour-beginning."
    ),
)
async def get_demand_db_slice(
    series: str | None = None,
    country: str | None = None,
    year_from: int = 2019,
    year_to: int | None = None,
    max_values: int = _MAX_VALUES,
) -> Any:
    out = await get_client().demand_db_slice(series, country, year_from, year_to)
    n = len(out.get("load_mw", []))
    cap = max(0, int(max_values))
    if n > cap:
        out["timestamps"] = out["timestamps"][:cap]
        out["load_mw"] = out["load_mw"][:cap]
        out["truncated"] = {"returned": cap, "total": n, "hint": "import_demand_db brings the whole window into the model"}
    return out


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    description=(
        "Import one series from the self-hosted demand database into the working model: a national bus, a Load "
        "and an hourly loads-p_set series over the chosen UTC years, with the snapshot axis (merged like the "
        "GUI's Add to workbook). country_iso is the map country (ISO-3, e.g. 'DEU'); series defaults to 'auto' "
        "(best national series for that country) or pass 'opsd/DE', 'eia930/ERCO'. Reads the local snapshot only - "
        "no network, no API key. Applied to the session on confirm."
    ),
)
async def import_demand_db(
    country_iso: str,
    year_from: int = 2019,
    year_to: int | None = None,
    series: str = "auto",
    fill_gaps: bool = True,
    confirm: bool = False,
) -> Any:
    filters = {
        "series": series,
        "year_from": year_from,
        "year_to": year_from if year_to is None else year_to,
        "fill_gaps": fill_gaps,
    }
    client = get_client()
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Import demand series {series!r} for {country_iso.upper()} {filters['year_from']}-{filters['year_to']} "
            "from the local demand database (replaces/merges the load and snapshots).",
            {"country_iso": country_iso, "dataset_ids": ["demand_db"], "filters": filters},
        )
    resp = await client.import_dataset(country_iso, ["demand_db"], filters)
    await client.apply_fragment(resp["fragment"])
    return {
        "status": "applied",
        "dataset_ids": resp.get("dataset_ids"),
        "country_iso": resp.get("country_iso"),
        "preview": resp.get("preview"),
    }


def _found(resp: dict[str, Any], **more: Any) -> dict[str, Any]:
    """What a fetch brought, without writing it: its summary and the rows of each sheet."""
    fragment = resp.get("fragment") or {}
    counts = {name: len(rows) for name, rows in (fragment.get("sheets") or {}).items() if isinstance(rows, list)}
    if fragment.get("snapshots"):
        counts["snapshots"] = len(fragment["snapshots"])
    kept = {k: resp[k] for k in ("source_id", "iso3", "year", "country_iso", "label", "dataset_ids", "preview") if k in resp}
    return {"status": "fetched", "written": False, **more, **kept, "rowsPerSheet": counts}


@mcp.tool(
    annotations=_RO,
    description="List the data-import sources Ragnarok knows, with their per-country datasets and filters.",
)
async def list_importers() -> Any:
    return await get_client().list_importers()


@mcp.tool(
    annotations=_RO,
    description="Which upstream data sources are reachable right now. For a source read as files (KPG193, WRI GPPD) ok also means that the files are there; error names a missing one. Optional comma-separated 'sources' to filter.",
)
async def source_health(sources: str | None = None) -> Any:
    return await get_client().source_health(sources)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    ),
    description="Fetch weather-derived capacity-factor profiles for the model's existing solar/wind fleet and attach them, aligning the snapshot axis to the window. source ∈ open-meteo (default) | pvgis | nasa-power — all keyless; re-run with a second source to cross-validate a profile. The turbine is yours: hub_height (m), wind_shear (exponent, None = 1/7), cut_in, rated_speed and cut_out (m/s). utc_offset may be a fraction (5.5). notes in the answer: hours without weather and years that were replaced. solar_carriers / wind_carriers are exactly the carriers that get a profile; without them the pick stored in the project (Forge) is used, and without one the names decide: guessedCarriers in the answer lists those, so tell the user. Attached again, the new profiles replace the earlier ones; the series and the snapshots of before are kept and come back when the entry is taken out of the log of renewables (get_function_log, remove_log_entry, go_back_in_log). Applied to the session on confirm.",
)
async def attach_renewable_profiles(
    date_from: str = "2019-01-01",
    date_to: str = "2019-01-31",
    performance_ratio: float = 0.9,
    utc_offset: float = 0,
    solar_carriers: list[str] | None = None,
    wind_carriers: list[str] | None = None,
    source: str | None = None,
    confirm: bool = False,
    hub_height: float = 100.0,
    wind_shear: float | None = None,
    cut_in: float = 3.0,
    rated_speed: float = 12.0,
    cut_out: float = 25.0,
) -> Any:
    client = get_client()
    args = {
        "dateFrom": date_from,
        "dateTo": date_to,
        "performanceRatio": performance_ratio,
        "utcOffset": utc_offset,
        "snapshots": "window",
        "solarCarriers": solar_carriers,
        "windCarriers": wind_carriers,
        "source": source or "open-meteo",
        "hubHeight": hub_height,
        "windShear": wind_shear,
        "cutIn": cut_in,
        "ratedSpeed": rated_speed,
        "cutOut": cut_out,
    }
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Attach renewable profiles {date_from}..{date_to} (fetches live weather).",
            args,
        )
    resp = await client.attach_renewable_profiles(**args)
    return {
        "status": "applied",
        "attached": resp.get("attached"),
        "skipped": resp.get("skipped"),
        "guessedCarriers": resp.get("guessedCarriers"),
        "sites": resp.get("sites"),
        "failedSites": resp.get("failedSites"),
        "notes": resp.get("notes"),
        "snapshotCount": len(resp.get("snapshots") or []),
    }


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    ),
    description="Fetch GloFAS river-discharge-shaped inflow (keyless Open-Meteo Flood API) for the model's hydro storage units and attach it as storage_units-inflow, aligning the snapshot axis to the window. hydro_carriers are exactly the carriers that get inflow; without them the pick stored in the project (Forge) is used, and without one the names decide: guessedCarriers in the answer lists those, so tell the user. Attached again, the new inflow replaces the earlier one; the series and the snapshots of before are kept and come back when the entry is taken out of the log of storage (get_function_log, remove_log_entry, go_back_in_log). Applied to the session on confirm.",
)
async def attach_hydro_inflow(
    date_from: str = "2019-01-01",
    date_to: str = "2019-12-31",
    target_capacity_factor: float = 0.35,
    utc_offset: float = 0,
    hydro_carriers: list[str] | None = None,
    confirm: bool = False,
) -> Any:
    client = get_client()
    args = {
        "dateFrom": date_from,
        "dateTo": date_to,
        "targetCapacityFactor": target_capacity_factor,
        "utcOffset": utc_offset,
        "snapshots": "window",
        "hydroCarriers": hydro_carriers,
    }
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Attach hydro inflow {date_from}..{date_to} (fetches live discharge).",
            args,
        )
    resp = await client.attach_hydro_inflow(**args)
    return {
        "status": "applied",
        "attached": resp.get("attached"),
        "skipped": resp.get("skipped"),
        "guessedCarriers": resp.get("guessedCarriers"),
        "sites": resp.get("sites"),
        "failedSites": resp.get("failedSites"),
        "notes": resp.get("notes"),
        "snapshotCount": len(resp.get("snapshots") or []),
    }


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    ),
    description="Import one source's datasets for a country and merge them into the working model. country_iso is ISO-3, like 'DEU' (list_import_countries); dataset_ids from list_importers, the datasets they depend on are fetched with them. filters = {filter id: value} with the filter ids and choices list_importers gives for the dataset; a filter that is left out has its default. A dataset that lists requires_secrets needs that API key on the backend (list_import_secrets). preview_only=true fetches the data and returns its summary and the rows per sheet without writing anything (the screen's Fetch before Add to workbook). Applied to the session on confirm.",
)
async def import_dataset(
    country_iso: str,
    dataset_ids: list[str],
    filters: dict[str, Any] | None = None,
    confirm: bool = False,
    preview_only: bool = False,
) -> Any:
    client = get_client()
    if preview_only:
        return _found(await client.import_dataset(country_iso, dataset_ids, filters))
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Import {dataset_ids} for {country_iso} (fetches live data).",
            {
                "country_iso": country_iso,
                "dataset_ids": dataset_ids,
                "filters": filters or {},
            },
        )
    resp = await client.import_dataset(country_iso, dataset_ids, filters)
    # Append like the GUI's "Add to workbook" — replacing whole sheets would drop
    # every existing generator/load the import doesn't mention.
    await client.apply_fragment(resp["fragment"])
    return {
        "status": "applied",
        "source_id": resp.get("source_id"),
        "dataset_ids": resp.get("dataset_ids"),
        "country_iso": resp.get("country_iso"),
        "preview": resp.get("preview"),
    }


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=True
    ),
    description="One-click: import a country's power plants, network and demand: assemble a runnable model for a country from keyless global sources (OSM network, power plants, demand) and load it as the working model. iso3 like 'DEU'. replace=true (default) replaces the current model; replace=false adds to it like the screen's Add to workbook. preview_only=true fetches the data and returns its summary and the rows per sheet without writing anything.",
)
async def one_click_model(iso3: str, confirm: bool = False, replace: bool = True, preview_only: bool = False) -> Any:
    client = get_client()
    if preview_only:
        return _found(await client.one_click_model(iso3))
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Build & load a one-click model for {iso3.upper()} ({'replaces' if replace else 'adds to'} the working model, fetches live data).",
            {"iso3": iso3, "replace": replace},
        )
    resp = await client.one_click_model(iso3)
    if replace:
        await client.load_fragment(resp["fragment"], filename=str(resp.get("label") or f"{iso3.upper()} one-click model"))
    else:
        await client.apply_fragment(resp["fragment"])
    return {
        "status": "applied",
        "mode": "replace" if replace else "merge",
        "iso3": resp.get("iso3"),
        "label": resp.get("label"),
        "dataset_ids": resp.get("dataset_ids"),
        "preview": resp.get("preview"),
    }


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, openWorldHint=True
    ),
    description="Assemble a runnable workbook for a country + year from its starter-pack recipe and load it. iso3 like 'DEU', year like '2030'. replace=true (default) replaces the current model; replace=false adds to it like the screen's Add to workbook. preview_only=true fetches the data and returns its summary and the rows per sheet without writing anything.",
)
async def build_starter_pack(iso3: str, year: str, confirm: bool = False, replace: bool = True, preview_only: bool = False) -> Any:
    client = get_client()
    if preview_only:
        return _found(await client.build_starter_pack(iso3, year))
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"Build & load the {iso3.upper()}/{year} starter pack ({'replaces' if replace else 'adds to'} the working model, fetches live data).",
            {"iso3": iso3, "year": year, "replace": replace},
        )
    resp = await client.build_starter_pack(iso3, year)
    if replace:
        await client.load_fragment(resp["fragment"], filename=str(resp.get("label") or f"{iso3.upper()} {year} starter pack"))
    else:
        await client.apply_fragment(resp["fragment"])
    return {
        "status": "applied",
        "mode": "replace" if replace else "merge",
        "iso3": resp.get("iso3"),
        "year": resp.get("year"),
        "label": resp.get("label"),
        "dataset_ids": resp.get("dataset_ids"),
        "preview": resp.get("preview"),
    }


@mcp.tool(annotations=_RO, description="The flat dataset registry: one entry per importable dataset across every source (id, source, kind, filters). Import with import_dataset.")
async def list_import_databases() -> Any:
    return await get_client().list_import_databases()


@mcp.tool(annotations=_RO, description="Country starter-pack recipes (country → years) that build_starter_pack can assemble.")
async def list_starter_packs() -> Any:
    return await get_client().list_starter_packs()


@mcp.tool(annotations=_RO, description="The country index importers accept (ISO codes and names). The first call may fetch Natural Earth boundaries.")
async def list_import_countries() -> Any:
    return await get_client().list_import_countries()


@mcp.tool(annotations=_RO, description="Recent data imports from the persistent provenance log (source, dataset, country, filters, time), newest first.")
async def get_import_provenance(limit: int = 50) -> Any:
    return await get_client().import_provenance(limit)


@mcp.tool(
    annotations=_RO,
    description="PyPSA-Earth: whether the workflow is set up on the server (and where), suggested checkout dirs, and every build job this backend knows about.",
)
async def pypsa_earth_status() -> Any:
    client = get_client()
    return {"available": await client.pypsa_earth_available(), "builds": await client.pypsa_earth_builds()}


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    description="Point Ragnarok at a pypsa-earth checkout on the server (must contain a Snakefile); an empty dir clears the setting. Re-call with confirm=true to apply.",
)
async def pypsa_earth_configure(directory: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Use {directory or '(none)'} as the PyPSA-Earth workflow.", {"dir": directory})
    return await get_client().pypsa_earth_configure(directory)


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    description="Start a PyPSA-Earth build for a country (country_iso is ISO-3, like 'DEU'): runs the snakemake workflow in the background (can take hours, downloads data). Returns a job id — poll pypsa_earth_build_status, then pypsa_earth_apply. Re-call with confirm=true to start.",
)
async def pypsa_earth_build(
    country_iso: str,
    country_name: str = "",
    horizon_year: int = 2030,
    carriers: list[str] | None = None,
    clusters: int = 10,
    confirm: bool = False,
) -> Any:
    req: dict[str, Any] = {
        "countryIso": country_iso,
        "countryName": country_name,
        "horizonYear": horizon_year,
        "clusters": clusters,
    }
    if carriers is not None:
        req["carriers"] = carriers
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(f"Start a PyPSA-Earth build for {country_iso} ({clusters} clusters, hours of compute).", req)
    return await get_client().pypsa_earth_build(req)


@mcp.tool(annotations=_RO, description="Status of one PyPSA-Earth build job (queued / running / done / error / stopped, phase, detail).")
async def pypsa_earth_build_status(job_id: str) -> Any:
    return await get_client().pypsa_earth_build_status(job_id)


@mcp.tool(
    annotations=_MUT,
    description="Stop a running PyPSA-Earth build. Completed workflow steps are kept, so a new build resumes from them. Re-call with confirm=true to apply.",
)
async def pypsa_earth_stop(job_id: str, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Stop PyPSA-Earth build {job_id}.", {"job_id": job_id})
    return await get_client().pypsa_earth_stop(job_id)


@mcp.tool(
    annotations=_MUT,
    description="Load a finished PyPSA-Earth build into Ragnarok. replace=true (default) makes it the working model; replace=false merges it into the current model like an import. Re-call with confirm=true to apply.",
)
async def pypsa_earth_apply(job_id: str, replace: bool = True, confirm: bool = False) -> Any:
    client = get_client()
    res = await client.pypsa_earth_build_result(job_id)
    fragment = (res or {}).get("fragment") or {}
    counts = (res or {}).get("counts")
    if _needs_confirm(cheap=False) and not confirm:
        return _preview(
            f"{'Replace the working model with' if replace else 'Merge into the working model'} PyPSA-Earth build {job_id}.",
            {"job_id": job_id, "counts": counts},
        )
    if replace:
        await client.load_fragment(fragment, f"PyPSA-Earth {job_id}")
    else:
        await client.apply_fragment(fragment)
    return {"status": "applied", "mode": "replace" if replace else "merge", "counts": counts}


# Tool areas (see catalogue.py).
declare_areas({
    "list_demand_db": "data",
    "get_demand_db_slice": "data",
    "import_demand_db": "data",
    "list_importers": "data",
    "source_health": "data",
    "attach_renewable_profiles": "data",
    "attach_hydro_inflow": "data",
    "import_dataset": "data",
    "one_click_model": "data",
    "build_starter_pack": "data",
    "list_import_databases": "data",
    "list_starter_packs": "data",
    "list_import_countries": "data",
    "get_import_provenance": "data",
    "pypsa_earth_status": "data",
    "pypsa_earth_configure": "data",
    "pypsa_earth_build": "data",
    "pypsa_earth_build_status": "data",
    "pypsa_earth_stop": "data",
    "pypsa_earth_apply": "data",
})
