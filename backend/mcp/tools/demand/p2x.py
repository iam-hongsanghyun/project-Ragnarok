"""P2X (power-to-X) tools: technology data, chain builder, LCOH / LCOA / LCOM results.

Registered on the shared ``mcp`` object from :mod:`backend.mcp.server`. Thin wrappers over the REST API (``/api/p2x/*``) through the :class:`RagnarokClient`;
nothing here imports ``backend.app``.

Tools:

* ``list_p2x_technologies`` - read-only: the technology data file (value, unit, source, cost year).
* ``load_p2x_technology_data`` - read-only: the values of that file as ``params`` of a chain, for the user to edit.
* ``preview_p2x_chain``     - read-only: what a chain spec would add to the working model (nothing is written).
* ``get_p2x_results``       - read-only: LCOH, LCOA, LCOM, e-fuel cost, cost waterfall, RFNBO compliance of a stored run.
* ``build_p2x_chain``       - WRITE (gated, confirm=true): merge the chain into the working model.
* ``get_p2x_chain_defaults``- read-only: the empty chain spec, the products, the model's default anchor bus.
* ``get_rfnbo_config``      - read-only: the session's stored RFNBO settings and the defaults.
* ``set_rfnbo_config``      - WRITE (cheap): store the session's RFNBO settings (what a run without options.rfnboConfig uses).
* ``check_rfnbo``           - read-only: pre-solve additionality / geographic-correlation checks (what each filter would drop).

RFNBO hourly / monthly matching is a run option too: pass
``options={"rfnboConfig": {"enabled": true, "temporal": "hourly"}}`` to ``submit_solve`` (or ``options_patch`` of
``submit_scenario``); ``describe_run_options(key="options.rfnboConfig")`` documents every field. A run that sets no
``rfnboConfig`` uses the settings stored with ``set_rfnbo_config`` (the P2X tab saves the same record).
"""

from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _MUT, _RO, _needs_confirm, _preview, get_client, mcp

_SPEC_HELP = (
    "spec keys: chainId, anchorBus, discountRate (fraction; blank = the rate of Settings), products (subset of H2, NH3, MeOH, eFuel), h2Bus, "
    "electrolyser {tech: aec|pem (required), extendable, pNom (MW_el; required unless extendable), pNomMax, enforceMinLoad, applyAvailability, buildYear}, "
    "storage {type: none|tank|cavern, compressor, extendable, eNom (MWh_H2), eNomMax}, co2 {source: dac|point; required for MeOH and eFuel}, "
    "synthesis {NH3|MeOH|eFuel: {extendable, pNom (MW_H2 in), pNomMax}}, productStorage {NH3|MeOH|eFuel: {enabled, extendable, eNom}}, "
    "offtake {H2|NH3|MeOH|eFuel: {mode: none|flat|profile, tonnesPerYear | mw, profile}}, designatedGenerators [generator names for RFNBO matching], "
    "componentType process|link (default process: the synthesis, ASU and CO2-capture steps are PyPSA Process components; link = multi-port Links), "
    "params {'<technology>.<parameter>': value} in the project's currency (get_p2x_chain_defaults lists them with unit and what a blank one means). Nothing is filled in: a size, "
    "choice or cost the chain needs is refused by name; ask the user, or offer load_p2x_technology_data."
)


async def _chain(spec: dict[str, Any] | None, apply: bool) -> dict[str, Any]:
    client = get_client()
    return await client._post("/api/p2x/chain", {"sessionId": client.session_id, "spec": spec or {}, "apply": apply})


def _trim(res: dict[str, Any]) -> dict[str, Any]:
    return {k: res.get(k) for k in ("applied", "rowCounts", "summary", "warnings", "spec") if k in res}


@mcp.tool(
    annotations=_RO,
    description=(
        "P2X technology data, example values that no chain uses by itself (load_p2x_technology_data gives them as params): electrolysers (alkaline, PEM), H2 compression and storage (tank, salt cavern), "
        "air separation, Haber-Bosch, methanol synthesis, Fischer-Tropsch, CO2 capture (DAC, point source), product tanks and water. Every "
        "parameter has value, unit, source (document, locator, year), cost year and currency. "
        "Optional 'technology' narrows to one key. Source: PyPSA/technology-data v0.15.0 (costs_2030.csv) and the "
        "Danish Energy Agency renewable-fuels catalogue."
    ),
)
async def list_p2x_technologies(technology: str | None = None) -> Any:
    data = await get_client()._get("/api/p2x/technologies")
    if technology:
        techs = data.get("technologies") or {}
        if technology not in techs:
            return {"error": f"Unknown technology {technology!r}.", "options": sorted(techs)}
        data = {**data, "technologies": {technology: techs[technology]}}
    return data


@mcp.tool(
    annotations=_RO,
    description=(
        "Load technology data for a P2X chain: the example values of the technology file as `params` in the project's currency, to check with the user, edit and pass in the spec of preview_p2x_chain / build_p2x_chain. "
        "Nothing reads that file by itself: call this only when the user asks for it. technologies = the ones the chain has, e.g. ['electrolyser_aec', 'h2_storage_tank', 'water']; default all. "
        "currency_per_eur = the project's currency for 1 EUR, required unless the project is in EUR. It writes nothing into the model."
    ),
)
async def load_p2x_technology_data(technologies: list[str] | None = None, currency_per_eur: float | None = None) -> Any:
    client = get_client()
    data = await client._get("/api/p2x/technologies", {"technology": ",".join(technologies) if technologies else "all", "currency_per_eur": currency_per_eur, "session_id": client.session_id})
    return {k: data.get(k) for k in ("params", "basis", "file")}


@mcp.tool(
    annotations=_RO,
    description=(
        "Preview a P2X chain (electrolyser, H2 compression and storage, ammonia / methanol / e-fuel synthesis, N2 and CO2 supply, product tanks, offtake loads) "
        "without changing the model: the components it would add with their size, efficiencies and overnight cost, row counts and warnings. " + _SPEC_HELP
    ),
)
async def preview_p2x_chain(spec: dict[str, Any] | None = None) -> Any:
    return _trim(await _chain(spec, apply=False))


@mcp.tool(
    annotations=_RO,
    description=(
        "P2X results of a stored run (hydrogen production cost): LCOH per kg H2, LCOA per t NH3, LCOM per t MeOH, e-fuel cost per MWh and per litre, a cost waterfall per product, "
        "electrolyser capacity factor and full-load hours, H2 store SoC, the RFNBO hourly and monthly compliance table (share of compliant hours and the "
        "unmatched electricity), additionality and geographic checks, and the Art. 4 grid-alternative checks. period selects the investment period of a "
        "pathway run; electricity_cost is 'nodal' (nodal price x consumption) or 'ppa' (designated generators' cost). The run must contain a P2X chain."
    ),
)
async def get_p2x_results(
    run_name: str, period: int | None = None, electricity_cost: str = "nodal", chain_id: str | None = None, include_series: bool = False
) -> Any:
    from urllib.parse import quote

    res = await get_client()._get(
        f"/api/p2x/results/{quote(run_name, safe='')}", {"period": period, "electricity_cost": electricity_cost, "chain_id": chain_id}
    )
    if not include_series and isinstance(res, dict):
        res.pop("series", None)
        res["seriesHint"] = "Per-snapshot series omitted; call with include_series=true to get them."
    return res


@mcp.tool(
    annotations=_MUT,
    description=(
        "Build a hydrogen (electrolyser) / ammonia / methanol / e-fuel power-to-X chain into the working model through the fragment merge (buses, carriers, Links, Stores, offtake Loads and the RAGNAROK_P2X "
        "registry row). Without confirm=true it returns the preview of what would be merged. After applying, solve as usual; add "
        "options={'rfnboConfig': {'enabled': true, 'temporal': 'hourly'}} to submit_solve for RFNBO matching. " + _SPEC_HELP
    ),
)
async def build_p2x_chain(spec: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        return _preview("Merge a P2X chain into the working model.", _trim(await _chain(spec, apply=False)))
    return _trim(await _chain(spec, apply=True))


@mcp.tool(
    annotations=_RO,
    description=(
        "What a P2X chain takes: the empty chain spec (every key; null = to be stated or left out), the products (H2, NH3, MeOH, eFuel), the model's first electricity bus, and `parameters`: every technology value with its unit and what a blank one means. "
        "Start here to see what a spec for preview_p2x_chain / build_p2x_chain looks like for THIS model."
    ),
)
async def get_p2x_chain_defaults() -> Any:
    client = get_client()
    return await client._get("/api/p2x/chain/defaults", {"session_id": client.session_id})


@mcp.tool(
    annotations=_RO,
    description=(
        "The session's stored RFNBO settings (EU renewable fuels of non-biological origin, Delegated Regulation 2023/1184: temporal matching hourly / monthly, additionality, geographic correlation) "
        "and the numbers of the Regulation used where none is set; config is null when never set. The matching period (temporal) and the price threshold have no default. A run that sets no options.rfnboConfig uses these. set_rfnbo_config stores them; check_rfnbo shows what they would do before a solve."
    ),
)
async def get_rfnbo_config() -> Any:
    client = get_client()
    return await client._get("/api/p2x/rfnbo/config", {"session_id": client.session_id})


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Store the session's RFNBO settings (conditions for certified renewable hydrogen: enabled, temporal hourly | monthly, additionality, geographic correlation, designated generators ...), the record the P2X tab edits. "
        "A run without options.rfnboConfig uses it. config holds the fields of describe_run_options(key='options.rfnboConfig'); an invalid field is refused with the valid choices. "
        "Without confirm=true (under autonomy manual) it returns the preview."
    ),
)
async def set_rfnbo_config(config: dict[str, Any], confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Store the session's RFNBO settings.", {"config": config})
    client = get_client()
    return await client._put("/api/p2x/rfnbo/config", {"sessionId": client.session_id, "config": config})


@mcp.tool(
    annotations=_RO,
    description=(
        "Pre-solve RFNBO checks on the working model: additionality (Art. 5(a)) and geographic correlation (Art. 7(1)(a)), which generators each filter would drop, the electrolysers and designated "
        "generators found, and whether a run with these settings would be refused (willBeRefused). Items that need attestation or a solved run (Art. 5(b), 7(1)(b)/(c), 4) are listed as such. "
        "config defaults to the stored settings (get_rfnbo_config)."
    ),
)
async def check_rfnbo(config: dict[str, Any] | None = None) -> Any:
    client = get_client()
    return await client._post("/api/p2x/rfnbo/checks", {"sessionId": client.session_id, **({"config": config} if config is not None else {})})


# Tool areas (see catalogue.py).
declare_areas({
    "get_p2x_chain_defaults": "p2x",
    "load_p2x_technology_data": "p2x",
    "get_rfnbo_config": "p2x",
    "set_rfnbo_config": "p2x",
    "check_rfnbo": "p2x",
    "list_p2x_technologies": "p2x",
    "preview_p2x_chain": "p2x",
    "get_p2x_results": "p2x",
    "build_p2x_chain": "p2x",
})
