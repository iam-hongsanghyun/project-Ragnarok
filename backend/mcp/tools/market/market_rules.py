"""The rules of a market run (RAGNAROK_SimMarket).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The backend turns a choice into edits of a sheet,
and they are applied as ``edit_sheet`` applies its own.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def choose(kind: str, effect: str, choice: dict[str, Any], confirm: bool) -> Any:
    """Plan a choice, then show it or apply it to its sheet."""
    client = get_client()
    plan = await client.plan_market_choice(kind, choice)
    if not plan["ops"]:
        return {"status": "unchanged", "sheet": plan["sheet"], "notes": plan["notes"]}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(effect, choice) | {"plan": plan}
    await client.patch_sheet(plan["sheet"], plan["ops"])
    return {"status": "applied", "sheet": plan["sheet"], "changes": plan["changes"], "notes": plan["notes"]}


@mcp.tool(
    annotations=_RO,
    description=(
        "Every rule the market of the market simulation can have (price setting, settlement, caps, reserve, adequacy), by group: name, what it means, unit, choices with their meaning, "
        "limits, need (yes: no run starts without it; when: else it must be stated in that case) and unstated (what holds without a row). rows: what the project states (sheet RAGNAROK_SimMarket), "
        "a name once per from_date; of = null marks a row no part of the market reads, wrong says why a value does not fit. missing: needed names without a row. "
        "group: dispatch, price, payments, offers, reserve, adequacy, operator, lines; blank = all. Set one with set_market_rule."
    ),
)
async def list_market_rules(group: str = "") -> Any:
    found = await get_client().get_market_rules()
    groups = [g["group"] for g in found["groups"]]
    if group and group not in groups:
        return {"error": f"no group {group!r}; there are {', '.join(groups)}"}
    of = {e["name"]: e["group"] for e in found["names"]}
    found["names"] = [{k: v for k, v in e.items() if k not in ("meaning", "blank")} | (
        {"choices": [{"value": c["value"], "about": c["about"]} for c in e["choices"]]} if e.get("choices") else {}) for e in found["names"] if group in ("", e["group"])]
    found["groups"] = {g["group"]: g["title"] for g in found["groups"] if group in ("", g["group"])}
    found["rows"] = [r for r in found["rows"] if not group or of.get(r["of"]) == group]
    return found


@mcp.tool(
    annotations=_EDIT,
    description=(
        "State one rule of the market (such as price_rule = zonal, payment_rule = as_offered, price_cap = 500) in the project (sheet RAGNAROK_SimMarket). name and its choices: "
        "list_market_rules; a further reserve product is reserve.<product>.<item>. from_date (YYYY-MM-DD): the value holds from that day on, beside earlier ones; blank = from the beginning. "
        "A row with the same name and from_date is changed, its other columns are kept. remove=true takes that row away. A value that does not fit is refused. Nothing has a default: ask the user. "
        "Guarded when autonomy=manual."
    ),
)
async def set_market_rule(
    name: str, value: str | float | bool | None = None, from_date: str = "", unit: str = "", source: str = "", remove: bool = False, confirm: bool = False
) -> Any:
    choice = {"name": name, "value": value, "from_date": from_date, "unit": unit, "source": source, "remove": remove}
    return await choose("market", f"{'Remove' if remove else 'State'} the market rule {name}{f' from {from_date}' if from_date else ''}.", choice, confirm)


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys(("list_market_rules", "set_market_rule"), "market"))
