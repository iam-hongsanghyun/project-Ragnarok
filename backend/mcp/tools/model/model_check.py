"""Model-check tools: checks before a run, and the fixes they point to.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``validate_model`` / ``check_model`` - read-only: pre-flight checks of the working model.
* ``consistency_check`` / ``network_analysis`` - read-only: PyPSA's own checks and the topology outputs (PTDF, cycles, ...).
* ``fill_discount_rate`` - WRITE/GATE: write discount_rate into every row with an overnight_cost (Forge, Settings -> Discount rate).
* ``clean_placeholder_bounds`` - WRITE/GATE: blank 1e9+ placeholder bounds so the row takes PyPSA's inf (Forge fix the model check points to).
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _RO, _gated_preview, _needs_confirm, get_client, mcp


def _forge_gate(preview: dict[str, Any], effect: str, confirm: bool) -> dict[str, Any] | None:
    """The gated preview for a Forge fix (the server's own count-only dry run), or ``None`` when it should be applied."""
    if _needs_confirm(cheap=False) and not confirm:
        return _gated_preview({"effect": effect, "wouldChange": preview})
    return None


@mcp.tool(
    annotations=_MUT,
    description=(
        "Write the project discount rate (fraction per year, 0.05 = 5 %) into the discount_rate column of every row that has an overnight_cost, so PyPSA annuitises each cost with it "
        "(Forge, the Settings -> Discount rate action). discount_rate is needed and has no default. overwrite=true also replaces a discount_rate a row already carries. Without confirm=true it returns the preview (the sheets it would rewrite, with row counts); "
        "re-call with confirm=true to write. Run it once after importing a model whose costs are overnight. "
        "The original rates are kept in the log (get_function_log): a repeat with another rate replaces the earlier fill, and remove_log_entry or go_back_in_log brings the originals back."
    ),
)
async def fill_discount_rate(discount_rate: float | None = None, overwrite: bool = False, confirm: bool = False) -> Any:
    client = get_client()
    body = {"sessionId": client.session_id, "discountRate": discount_rate, "overwrite": overwrite}
    preview = await client._post("/api/forge/fill-discount-rate", {**body, "apply": False})
    gated = _forge_gate(preview, f"Write discount_rate={discount_rate:g} into every row with an overnight_cost.", confirm)
    if gated is not None:
        return gated
    if not preview.get("sheets"):
        return {**preview, "status": "nothing to change"}
    return await client._post("/api/forge/fill-discount-rate", {**body, "apply": True})


@mcp.tool(
    annotations=_MUT,
    description=(
        "Blank every finite placeholder bound of 1e9 or more (1e12 standing for 'no limit') so the row takes PyPSA's inf default (Forge fix; check_model flags these). "
        "Without confirm=true it returns the preview (the sheets it would rewrite with row counts, and the cells it would clear); re-call with confirm=true to write. "
        "The bounds are kept in the log (get_function_log): a repeat on the same cells replaces the earlier entry, and remove_log_entry or go_back_in_log brings them back."
    ),
)
async def clean_placeholder_bounds(confirm: bool = False) -> Any:
    client = get_client()
    body = {"sessionId": client.session_id}
    preview = await client._post("/api/forge/clean-placeholder-bounds", {**body, "apply": False})
    gated = _forge_gate(preview, "Clear 1e9+ placeholder bounds in the working model.", confirm)
    if gated is not None:
        return gated
    if not preview.get("sheets"):
        return {**preview, "status": "nothing to change"}
    return await client._post("/api/forge/clean-placeholder-bounds", {**body, "apply": True})


@mcp.tool(
    annotations=_RO,
    description="Run PyPSA's n.consistency_check on the working model (no solve): returns errors (strict failures such as maintenance/phase-shift/scenario-invariant violations) and every warning. strict=['all'] makes all checks errors; check_dtypes adds dtype checks. Run before submit_solve.",
)
async def consistency_check(strict: list[str] | None = None, check_dtypes: bool = False, options: dict[str, Any] | None = None) -> Any:
    return await get_client().consistency_check(strict, check_dtypes, options)


@mcp.tool(
    annotations=_RO,
    description="Grid-analysis outputs of the topology (no solve): include any of subnetworks (slack bus/generator), ptdf, bodf, cycles, adjacency, incidence. cycle_basis_method bfs-refined|paton. Every matrix is returned whole unless max_branches (or, when it is not given, the run setting limitMatrixBranches) is set: larger ones are then omitted with a reason.",
)
async def network_analysis(include: list[str] | None = None, cycle_basis_method: str = "bfs-refined", max_branches: int | None = None) -> Any:
    return await get_client().network_analysis(include, cycle_basis_method, max_branches)


@mcp.tool(
    annotations=_RO,
    description="Validate the working model WITHOUT solving — the check a run must pass (missing required fields, duplicate names, every row that names a bus the model lacks, time series that do not match the snapshots or the components, an empty window, constraint text that does not parse, constraints on carriers the model lacks, a word that is no choice of its option, an overnight_cost without a discount_rate, an input that a module in use lacks). errors names every one at once, in the words with which submit_solve would refuse. Run this before submit_solve to catch errors in one call instead of waiting minutes for a solve to fail. scenario / options: check that run body (keys as in submit_solve; missing ones come from the project); scenario_id: check a saved scenario (scenario / options then replace single keys of it).",
)
async def validate_model(
    scenario: dict[str, Any] | None = None, options: dict[str, Any] | None = None, scenario_id: str | None = None
) -> Any:
    client = get_client()
    if scenario_id:
        body = await client.resolve_scenario(scenario_id)
        scenario, options = {**body["scenario"], **(scenario or {})}, {**body["options"], **(options or {})}
    if scenario is None and options is None:
        return await client.validate_case()
    return await client.validate_run(scenario or {}, options or {})


@mcp.tool(
    annotations=_RO,
    description=(
        "Answer 'is this the model I asked for?' by READING the model back. Returns a "
        "back-brief (component counts, load peak and energy, each generator's capacity "
        "and marginal cost, what is extendable, the snapshot span) plus findings for the "
        "traps that read as fine and are not: a temporal sheet misaligned to `snapshots` "
        "(uncovered hours solve as ZERO while the run reports Optimal), p_set pinning a "
        "generator, p_min_pu without unit commitment, extendable capacity with no capital "
        "cost, a non-finite lifetime, isolated buses, no load, load shedding present, a run mode that a run would refuse. "
        "Use it after building or changing a model and BEFORE reporting results — and "
        "quote the back-brief to the user rather than your own account of what you did, "
        "because the whole value is that this can disagree with your intent. Findings are "
        "observations, not errors: several are legitimate when deliberate. errors are what validate_model names: a run is refused for them."
    ),
)
async def check_model() -> Any:
    return await get_client().model_check()


# Tool areas (see catalogue.py).
declare_areas({
    "fill_discount_rate": "build",
    "clean_placeholder_bounds": "build",
    "consistency_check": "inspect",
    "network_analysis": "inspect",
    "validate_model": "inspect",
    "check_model": "inspect",
})
