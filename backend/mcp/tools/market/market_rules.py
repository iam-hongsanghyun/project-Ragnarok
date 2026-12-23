"""Choosing the rules of a market run: the market's own (RAGNAROK_SimMarket) and what each company decides by (RAGNAROK_SimRules, SimRuleValues).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The backend turns a choice into edits of a sheet,
and they are applied as ``edit_sheet`` applies its own.
"""
from __future__ import annotations

from typing import Any

from ...catalogue import declare_areas
from ...server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _choose(kind: str, effect: str, choice: dict[str, Any], confirm: bool) -> Any:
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
    return await _choose("market", f"{'Remove' if remove else 'State'} the market rule {name}{f' from {from_date}' if from_date else ''}.", choice, confirm)


@mcp.tool(
    annotations=_RO,
    description=(
        "What companies of the market simulation decide by (decision rules by company, offer strategies): rules = those the connected power pack offers and the user's own, for each decision, with the values the "
        "user must give (name, unit, many = a list) and what it reads; held = the rule and values that hold for each actor and whether they come from its own row or its type's (an actor's wins); "
        "stated = rows of RAGNAROK_SimRules and SimRuleValues; missing = values still to be given, in the pack's words; connected and why = whether there is a pack. "
        "actor: only what holds for this actor. decision: only this one, such as offer, outage, build, demand. Set with set_company_rule, then set_company_rule_values."
    ),
)
async def list_company_rules(actor: str = "", decision: str = "") -> Any:
    found = await get_client().get_company_rules()
    names = [w["name"] for w in found["whom"] if w["kind"] == "actor"]
    if actor and actor not in names:
        return {"error": f"no actor {actor!r} in RAGNAROK_SimActors; there are {', '.join(names) or 'none'}"}
    decisions = list(dict.fromkeys(d["decision"] for d in found["decisions"]))
    if decision and decision not in decisions:
        return {"error": f"no decision {decision!r}; there are {', '.join(decisions)}"}
    found["held"] = [h for h in found["held"] if actor in ("", h["actor"]) and decision in ("", h["decision"])]
    found["rules"] = [r for r in found["rules"] if decision in ("", r["decision"])]
    return found


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Choose the rule an actor or a whole type of the market simulation decides by, in RAGNAROK_SimRules. applies_to: an actor or a type of RAGNAROK_SimActors; an actor's own row wins over "
        "its type's. stage: LT (year), MT (month), ST (day). decision and rule: list_company_rules. active=false switches it off (an actor's own row that is off also keeps its type's rule from it). "
        "order: smaller decides first; '' clears it. What is not given stays. remove=true takes the row away. The values the rule needs come next: set_company_rule_values. Guarded when autonomy=manual."
    ),
)
async def set_company_rule(
    applies_to: str, stage: str, decision: str, rule: str = "", active: bool | None = None, order: float | str | None = None, remove: bool = False, confirm: bool = False
) -> Any:
    choice = {"applies_to": applies_to, "stage": stage, "decision": decision, "rule": rule, "active": active, "order": order, "remove": remove}
    what = "Remove the row of" if remove else "Set the rule of"
    return await _choose("rule", f"{what} {applies_to} for {decision} ({stage}).", choice, confirm)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Give the values a company's rule asks for (such as a list of markups), in RAGNAROK_SimRuleValues: values = {name: number}, a list where the rule asks many ({'markup': [0, 10, 20]} becomes markup/1, markup/2, "
        "...; the list replaces the one that is there), null removes one. Names and units: list_company_rules. applies_to: an actor or a type; an actor's value wins over its type's. A new row has the unit the "
        "rule asks for; units={name: unit} states another, such as EUR/MWh. source: where the numbers come from. Nothing has a default: ask the user for every number. Guarded when autonomy=manual."
    ),
)
async def set_company_rule_values(
    applies_to: str, decision: str, values: dict[str, float | list[float] | None], units: dict[str, str] | None = None, source: str = "", confirm: bool = False
) -> Any:
    choice = {"applies_to": applies_to, "decision": decision, "values": values, "units": units or {}, "source": source}
    return await _choose("values", f"Give {applies_to} the values {', '.join(values)} for {decision}.", choice, confirm)


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys(("list_market_rules", "set_market_rule", "list_company_rules", "set_company_rule", "set_company_rule_values"), "market"))
