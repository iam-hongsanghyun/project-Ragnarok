"""Expansion tool: ``set_carrier_growth_limit`` (WRITE/GATE), a carrier's growth limits on the carriers sheet.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _MUT, _needs_confirm, _preview, get_client, mcp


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


# Tool areas (see catalogue.py).
declare_areas({
    "set_carrier_growth_limit": "policy",
})
