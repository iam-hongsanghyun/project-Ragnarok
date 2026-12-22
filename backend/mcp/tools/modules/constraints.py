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
    description="Set a carrier's PyPSA growth limits on the carriers sheet: max_growth (MW of NEW capacity per investment period) and/or max_relative_growth (ratio). They only bind in multi-period (pathway) runs; validate_model warns otherwise. clear=true takes both limits off the carrier.",
)
async def set_carrier_growth_limit(carrier: str, max_growth: float | None = None, max_relative_growth: float | None = None, confirm: bool = False, clear: bool = False) -> Any:
    client = get_client()
    if clear:
        rows = (await client.get_sheet_page("carriers", 0, 1_000_000) or {}).get("rows") or []
        hits = [i for i, r in enumerate(rows) if str(r.get("name")) == carrier]
        if not hits:
            return {"error": f"no carrier {carrier!r} on the carriers sheet."}
        if _needs_confirm(cheap=True) and not confirm:
            return _preview(f"Take the growth limits off carrier {carrier!r}.", {"carrier": carrier})
        columns = [c for c in ("max_growth", "max_relative_growth") if any(c in rows[i] for i in hits)]
        await client.patch_sheet("carriers", [{"op": "set", "row": i, "column": c, "value": None} for i in hits for c in columns])
        return {"status": "applied", "carrier": carrier, "cleared": columns}
    if max_growth is None and max_relative_growth is None:
        return {"status": "error", "detail": "Give max_growth and/or max_relative_growth."}
    edits = {"max_growth": max_growth, "max_relative_growth": max_relative_growth}
    edits = {k: v for k, v in edits.items() if v is not None}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set growth limits on carrier {carrier!r}.", {"carrier": carrier, **edits})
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
        "'gen(gas) <= 120000' or 'emissions <= 5000'. One line is a sum of terms, <=, >= or ==, and a sum of terms; a term is [number *] "
        "gen (MWh over the run) | cap (MW) | emissions (tCO2), each for every generator or for a selection in brackets, or load_shed (MWh), or a number; "
        "cf(S) >= 0.5 (capacity factor, 0-1) stands alone. A selection is carriers, gen(solar & wind), or a column and its values, "
        "cap(owner, \"Company A\"); names with spaces go in double quotes; # starts a comment. After a run, get_analytics(run).appliedConstraints lists each "
        "constraint with its shadow price. list_scenarios returns the present text. Lines are parsed with the solver's own parser and the "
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
