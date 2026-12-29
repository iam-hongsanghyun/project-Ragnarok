"""Constraint tool: ``set_custom_dsl`` (WRITE), replace the model's custom-constraint DSL sheet.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _needs_confirm, _preview, get_client, mcp


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Add custom constraints, e.g. a CO2 emissions cap or a generation limit per carrier: replace the model's custom-constraint DSL sheet (RAGNAROK_CustomDSL) — one constraint per line, e.g. "
        "'gen(gas) <= 120000' or 'emissions <= 5000'. One line is a sum of terms, <=, >= or ==, and a sum of terms; a term is [number *] "
        "gen (MWh over the run) | cap (MW) | emissions (tCO2), each for every generator or for a selection in brackets, or load_shed (MWh), or a number; "
        "cf(S) >= 0.5 (capacity factor, 0-1) stands alone. A selection is carriers, gen(solar & wind), or a column and its values, "
        "cap(owner, \"Company A\"); gen(carrier=solar & region=north) takes what meets every condition (| between alternatives). component.attribute is a variable or input of any component, "
        "with the same selections: link.p, line.s, storage_unit.p_store, store.e_nom, load.p_set (demand), e.g. gen(solar) >= 0.3 * load.p_set; "
        "names with spaces go in double quotes; # starts a comment. After a run, get_analytics(run).appliedConstraints lists each "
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
    "set_custom_dsl": "policy",
})
