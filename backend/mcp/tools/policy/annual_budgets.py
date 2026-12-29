"""Annual-budgets module tools.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``.

* ``get_annual_budgets`` - read-only: the budget rows and the horizon values the module would write.
* ``set_annual_budget``  - WRITE (cheap): add / replace one annual budget row.
* ``apply_annual_budgets`` - WRITE (gated, confirm=true): write the horizon values into the component rows.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _MUT, _RO, _needs_confirm, _preview, get_client, mcp


async def _post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    client = get_client()
    return await client._post(path, {"sessionId": client.session_id, **body})


@mcp.tool(annotations=_RO, description=(
    "The annual-budgets sheet (RAGNAROK_AnnualBudgets) and the horizon values the module writes for the model's own horizon: annual x sum(w)/8760 for e_sum_min / "
    "e_sum_max (generators) and the constant of a GlobalConstraint (primary_energy CO2 cap, operational_limit). Pathway: e_sum is one whole-horizon total; a "
    "global constraint with investment_period gets annual x period hours/8760 x years. Returns {rows (the sheet), table (horizon values), notes}. "
    "With run_name (a stored run) it returns instead what that run applied against what the solve achieved: per budget the annual figure, the horizon value, the achieved value read back from the network, "
    "the shadow price (dual) and whether the annual budget did bind."))
async def get_annual_budgets(pathway_config: dict[str, Any] | None = None, run_name: str | None = None) -> Any:
    client = get_client()
    if run_name:
        return await client._get(f"/api/runs/{quote(run_name, safe='')}/annual-budgets")
    sheet = await client._get("/api/annual-budgets", {"session_id": client.session_id})
    preview = await _post("/api/annual-budgets/preview", {"pathwayConfig": pathway_config})
    return {"sheet": sheet.get("sheet"), "rows": sheet.get("rows", []), **preview}


@mcp.tool(annotations=_EDIT, description=(
    "Cap or floor the annual energy (MWh) of one generator, or change the annual limit of a row of the global_constraints sheet, such as a CO2 cap (tCO2) (annual budget). For a whole carrier or a month use the sheet RAGNAROK_PeriodBudgets (edit_sheet) or set_run_settings(constraints). Add or replace one annual budget: component generators | global_constraints, name, attribute e_sum_max | e_sum_min | constant, annual (per year, in the "
    "attribute's unit). year_hours: hours of the year the value is for, a number or 'calendar' (8784 in a leap year); '' = 8760, and without it the row keeps what it states. The horizon value reaches PyPSA at run time; apply_annual_budgets writes it into the workbook rows."))
async def set_annual_budget(component: str, name: str, attribute: str, annual: float, confirm: bool = False, year_hours: float | str | None = None) -> Any:
    body = {"component": component, "name": name, "attribute": attribute, "annual": annual, **({} if year_hours is None else {"yearHours": year_hours})}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(f"Set the annual budget {component}.{name}.{attribute} = {annual:g}/yr.", body)
    return await _post("/api/annual-budgets/set", body)


@mcp.tool(annotations=_MUT, description=(
    "Write the module's horizon values (annual x sum(w)/8760) into the e_sum / constant cells of the working model, so the workbook shows what PyPSA gets. "
    "Without confirm=true it returns the preview. Re-apply after the snapshots or the horizon change: a repeat replaces "
    "what was applied before. The original values are kept: get_function_log (generation, policy, ...), remove_log_entry, go_back_in_log."))
async def apply_annual_budgets(pathway_config: dict[str, Any] | None = None, confirm: bool = False) -> Any:
    if _needs_confirm(cheap=False) and not confirm:
        prev = await _post("/api/annual-budgets/preview", {"pathwayConfig": pathway_config})
        return _preview("Write the annual-budget horizon values into the model.", prev)
    return await _post("/api/annual-budgets/apply", {"pathwayConfig": pathway_config})


# Tool areas (see catalogue.py).
declare_areas({
    "get_annual_budgets": "policy",
    "set_annual_budget": "policy",
    "apply_annual_budgets": "policy",
})
