"""Policy sets of the market simulation (RAGNAROK_SimPolicies): see them with what holds for each project, state, switch, move, copy, rename, delete.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The backend turns a choice into edits of the sheet, the
same ones the card of the screen makes, and they are applied as ``edit_sheet`` applies its own.
"""
from __future__ import annotations

from typing import Any, Literal

from ...catalogue import declare_areas
from ...server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _choose(kind: str, effect: str, choice: dict[str, Any], confirm: bool) -> Any:
    """Plan a choice, then show it or apply it. The run setting ``policy`` follows a set that gets another name."""
    client = get_client()
    choice = {k: v for k, v in choice.items() if v is not None}
    plan = await client.plan_policy_choice(kind, choice)
    follows: dict[str, Any] | None = None
    if kind in ("rename", "delete") and (await client.get_market_settings())["settings"].get("policy") == choice["policy"]:
        if kind == "rename":
            follows = {"policy": plan["renamed"]["to"]}
        else:
            plan["notes"].append(f"The run setting policy still names {choice['policy']}: set another one, or null for none, with set_market_settings.")
    if not plan["ops"]:
        return {"status": "unchanged", "sheet": plan["sheet"], "notes": plan["notes"]}
    more = {"run_setting": follows} if follows else {}
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(effect, choice) | {"plan": plan} | more
    await client.patch_sheet(plan["sheet"], plan["ops"])
    if follows:
        await client.set_market_settings(follows)
    return {"status": "applied", "sheet": plan["sheet"], "policy": plan["policy"], "changes": plan["changes"], "notes": plan["notes"]} | more


@mcp.tool(
    annotations=_RO,
    description=(
        "Policy sets of the market simulation (정책 묶음: 보조금, 정책대출, 보증, 장기계약, 탄소가격) and one of them in full. instruments: every instrument a set can have, with its block (parts that only work together), "
        "what it means, units, limits and formulas (get_finance_formulas). sets: the sets there are. rows: those of policy (blank = the first), on or off, block null = no part reads that instrument, wrong = why a row does not fit. "
        "projects: for each candidate project and its actors the row that holds for each instrument in year, its place (project before actor, type, carrier, all; at the same target a row with a region goes first), over = the wider rows it goes before, missing = parts a "
        "block still needs, wrong = what stops the project. unreached: projects no row reaches. plants: the same for plants that stand, of the instruments that act on them (their list plants), year = year of operation. rows[].reaches: whom a row is for by target and region, out = left out, by = the narrower row that holds there. regions: what region can name, region_hint: what to fill in for them. asks: what a block needs where loan terms are stated or from_risk, and which projects that is. targets, contracts: "
        "what applies_to and long_contract can name. year of the decision: blank = first year of the run settings. project: only this one."
    ),
)
async def list_policy_sets(policy: str = "", year: int | None = None, project: str = "") -> Any:
    found = await get_client().get_policy_sets(policy, year)
    names = [s["policy"] for s in found["sets"]]
    if policy and policy not in names:
        return {"error": f"no policy set {policy!r}; there are {', '.join(names) or 'none'}. set_policy_values makes one with its first instrument"}
    there = [t["name"] for t in found["targets"] if t["kind"] == "project"]
    if project and project not in there:
        return {"error": f"no project {project!r} in RAGNAROK_SimProjects; there are {', '.join(there) or 'none'}"}
    found["projects"] = [p for p in found["projects"] if project in ("", p["project"])]
    found["instruments"] = [{k: v for k, v in e.items() if k != "meaning"} for e in found["instruments"]]
    found["groups"] = {g["group"]: g["title"] for g in found["groups"]}
    return found


@mcp.tool(
    annotations=_EDIT,
    description=(
        "State instruments of a policy set (정책 수단과 값 넣기) in RAGNAROK_SimPolicies; a new policy name makes the set. values = {instrument: value}, null removes that row; names, units, limits and what works only "
        "together (all of a block in one call): list_policy_sets. units = {instrument: unit}, needed for a new row where there is a choice (currency/MW or 0-1, a share; rates are 0-1, 0.02 = 2 %). applies_to: all, a "
        "carrier, a type, an actor, a project or, for what acts on it (carbon_price and the carbon_ instruments, long_contract, REC income), a plant that stands; the narrowest holds. region: only in these regions of list_policy_sets (list or commas), together with applies_to, such as solar in one region; blank = everywhere. leave_out: projects and plants it does not hold for, [] clears. Several carriers for one value: a row each, move_policy_instrument(also=true). from_year, to_year: years of the decision it holds in; one instrument can have a row per span of years. region and from_year name the row, so leave it blank for the "
        "row without them. source: where the numbers come from. terms: real or nominal, for rates. What is not given stays, '' clears. long_contract takes the name of a contract of RAGNAROK_SimContracts. "
        "Carbon (탄소가격 하한, 유상할당): carbon_price in currency/t; carbon_floor = lowest price of a tonne, a charge on top paid to carbon_floor_receiver, or without that row a floor of the allowance price; carbon_paid_share = share to be bought; "
        "carbon_free_benchmark (t/MWh) and carbon_free_amount (t/year, t/MW/year) = free allowances; carbon_receiver is paid (needed with any of them); carbon_surplus_buyer buys what is left, without it that lapses. These hold year by year, so a "
        "rising share is a row per span of years, and in a year without a carbon_price row a tonne costs nothing. With a share below 1 and no benchmark or amount, RAGNAROK_SimMarket needs carbon_in_offer = full, paid or share (then carbon_offer_share). "
        "Nothing has a default: ask the user for every number. Afterwards list_policy_sets shows what is still missing. Guarded when autonomy=manual."
    ),
)
async def set_policy_values(
    policy: str, values: dict[str, float | str | None], applies_to: str = "all", region: list[str] | str = "",
    leave_out: list[str] | str | None = None, from_year: int | None = None, to_year: int | str | None = None, units: dict[str, str] | None = None, source: str | None = None, terms: str | None = None, confirm: bool = False
) -> Any:
    choice = {"policy": policy, "values": values, "applies_to": applies_to, "region": region or None, "leave_out": leave_out, "from_year": from_year, "to_year": to_year,
              "units": units, "source": source, "terms": terms}
    return await _choose("values", f"State {', '.join(values)} of the policy set {policy} for {applies_to}{f' in {region}' if region else ''}.", choice, confirm)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Switch an instrument of a policy set on or off (정책 수단 켜고 끄기). Off keeps its numbers, and nothing uses them: not the finance, the market, the baseline or a run; a contract that only it opens stays closed. "
        "instrument: an instrument or a block of list_policy_sets ('guarantee' is all of its parts). applies_to, region and from_year: only the rows of that target, region and first year ('' = without one); not given = all of them. "
        "Guarded when autonomy=manual."
    ),
)
async def switch_policy_instrument(
    policy: str, instrument: str, active: bool, applies_to: str | None = None, region: list[str] | str | None = None, from_year: int | str | None = None,
    confirm: bool = False
) -> Any:
    choice = {"policy": policy, "instrument": instrument, "active": active, "applies_to": applies_to, "region": region, "from_year": from_year}
    return await _choose("switch", f"Switch {instrument} of the policy set {policy} {'on' if active else 'off'}.", choice, confirm)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Give an instrument or a whole block of a policy set another target, region or years, or leave single projects and plants out (정책 적용 대상, 지역, 제외, 기간 바꾸기), with its values kept. applies_to, region and from_year say which rows ('' = without one; not given = all). "
        "to_applies_to, to_region: as in set_policy_values, to_region '' = everywhere. to_leave_out: the whole list of names it does not hold for, [] clears. to_from_year, to_to_year: the new years, '' clears one. What is not given stays. also=true keeps the rows and states the same values there too, such as for a second carrier. Guarded when autonomy=manual."
    ),
)
async def move_policy_instrument(
    policy: str, instrument: str, applies_to: str | None = None, region: list[str] | str | None = None, from_year: int | str | None = None,
    to_applies_to: str | None = None, to_region: list[str] | str | None = None, to_leave_out: list[str] | str | None = None, to_from_year: int | str | None = None,
    to_to_year: int | str | None = None, also: bool = False, confirm: bool = False
) -> Any:
    to = {k: v for k, v in {"applies_to": to_applies_to, "region": to_region, "leave_out": to_leave_out, "from_year": to_from_year, "to_year": to_to_year}.items() if v is not None}
    choice = {"policy": policy, "instrument": instrument, "applies_to": applies_to, "region": region, "from_year": from_year, "to": to, "also": also or None}
    return await _choose("move", f"{'Also state' if also else 'Change'} whom, where or when {instrument} of the policy set {policy} is for.", choice, confirm)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Copy, rename or delete a whole policy set (정책 묶음 복사, 이름 바꾸기, 삭제). action=copy: every row again under new_name, such as K1 = K0 and more; then set_policy_values adds to it. action=rename: new_name in every row, "
        "and in the run setting policy where it names the set. action=delete: takes its rows away. Guarded when autonomy=manual."
    ),
)
async def change_policy_set(action: Literal["copy", "rename", "delete"], policy: str, new_name: str | None = None, confirm: bool = False) -> Any:
    return await _choose(action, f"{action.capitalize()} the policy set {policy}{f' as {new_name}' if new_name else ''}.", {"policy": policy, "new_name": new_name}, confirm)


# Tool areas (see catalogue.py).
declare_areas(dict.fromkeys(("list_policy_sets", "set_policy_values", "switch_policy_instrument", "move_policy_instrument", "change_policy_set"), "market"))
