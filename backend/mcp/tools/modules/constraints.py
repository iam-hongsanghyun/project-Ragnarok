"""Constraint tools: the custom-constraint DSL sheet and carrier growth limits.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``set_custom_dsl``           - WRITE: replace the model's custom-constraint DSL sheet.
* ``set_carrier_growth_limit`` - WRITE/GATE: a carrier's growth limits on the carriers sheet.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _EDIT, _MUT, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_MUT,
    description="Set a carrier's PyPSA growth limits on the carriers sheet: max_growth (MW of NEW capacity per investment period) and/or max_relative_growth (ratio). They only bind in multi-period (pathway) runs; validate_model warns otherwise.",
)
async def set_carrier_growth_limit(carrier: str, max_growth: float | None = None, max_relative_growth: float | None = None, confirm: bool = False) -> Any:
    if max_growth is None and max_relative_growth is None:
        return {"status": "error", "detail": "Give max_growth and/or max_relative_growth."}
    edits = {"max_growth": max_growth, "max_relative_growth": max_relative_growth}
    edits = {k: v for k, v in edits.items() if v is not None}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set growth limits on carrier {carrier!r}.", {"carrier": carrier, **edits})
    client = get_client()
    done = []
    for attr, value in edits.items():
        req = {
            "target": "carriers", "attribute": attr, "temporal": False,
            "filters": [{"column": "name", "op": "eq", "value": carrier}],
            "edit": {"op": "set", "amount": float(value)},
        }
        done.append(await client.forge_query(True, req))
    return {"status": "applied", "carrier": carrier, "edits": edits, "results": done}


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Add custom constraints, e.g. a CO2 emissions cap or a generation limit per carrier: replace the model's custom-constraint DSL sheet (RAGNAROK_CustomDSL) — one constraint per line, e.g. "
        "'gen(\"gas\") <= 120' or 'emissions() <= 5000'. Lines are parsed with the solver's own parser and the "
        "save is refused if any line does not parse (allow_errors=true saves anyway; such a sheet then blocks "
        "runs that use it). An empty text clears the sheet. The sheet applies to runs that carry no "
        "constraintSpecs/customDsl of their own."
    ),
)
async def set_custom_dsl(text: str, allow_errors: bool = False, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=True) and not confirm:
        return _preview("Replace the custom-constraint DSL sheet.", {"text": text, "allow_errors": allow_errors})
    return await get_client().set_custom_dsl(text, allow_errors=allow_errors)


# Tool areas (see catalogue.py).
declare_areas({
    "set_carrier_growth_limit": "policy",
    "set_custom_dsl": "policy",
})
