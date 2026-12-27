"""What each company of a market run decides by (RAGNAROK_SimRules, SimRuleValues).

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The backend turns a choice into edits of a sheet,
and they are applied as ``edit_sheet`` applies its own.
"""
from __future__ import annotations

from typing import Any

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, get_client, mcp

from .market_rules import choose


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
    return await choose("rule", f"{what} {applies_to} for {decision} ({stage}).", choice, confirm)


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
    return await choose("values", f"Give {applies_to} the values {', '.join(values)} for {decision}.", choice, confirm)


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys(("list_company_rules", "set_company_rule", "set_company_rule_values"), "market"))
