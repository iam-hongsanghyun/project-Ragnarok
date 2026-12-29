"""Policy sets of the market simulation (RAGNAROK_SimPolicies): see them with what holds for each project, state, switch, move, copy, rename, delete.

Thin wrappers over the REST API via :class:`RagnarokClient`; nothing here imports ``backend.app``. The backend turns a choice into edits of the sheet, the
same ones the card of the screen makes, and they are applied as ``edit_sheet`` applies its own.
"""
from __future__ import annotations

from typing import Any, Literal

from backend.mcp.catalogue import declare_areas
from backend.mcp.server import _EDIT, _RO, _needs_confirm, _preview, get_client, mcp


async def _choose(kind: str, effect: str, choice: dict[str, Any], confirm: bool) -> Any:
    """Plan a choice, then show it or apply it. The run setting ``policy`` or ``policies`` follows a set that gets another name."""
    client = get_client()
    choice = {k: v for k, v in choice.items() if v is not None}
    plan = await client.plan_policy_choice(kind, choice)
    follows: dict[str, Any] | None = None
    now = (await client.get_market_settings())["settings"] if kind in ("rename", "delete") else {}
    named = "policy" if now.get("policy") == choice.get("policy") and now.get("policy") else "policies" if choice.get("policy") in now.get("policies", []) else None
    if named and kind == "rename":
        old, to = choice["policy"], plan["renamed"]["to"]
        follows = {named: to if named == "policy" else [to if p == old else p for p in now[named]]}
    elif named:
        plan["notes"].append(f"The run setting {named} still names {choice['policy']}: change it with set_market_settings.")
    others = plan.pop("also", [])
    if not plan["ops"]:
        return {"status": "unchanged", "sheet": plan["sheet"], "notes": plan["notes"]}
    more: dict[str, Any] = ({"run_setting": follows} if follows else {}) | ({"also": others} if others else {})
    if _needs_confirm(cheap=True) and not confirm:
        return _preview(effect, choice) | {"plan": plan} | more
    for part in (plan, *others):
        await client.patch_sheet(part["sheet"], part["ops"])
    if follows:
        await client.set_market_settings(follows)
    return {"status": "applied", "sheet": plan["sheet"], "policy": plan["policy"], "changes": plan["changes"], "notes": plan["notes"]} | more


@mcp.tool(
    annotations=_RO,
    description=(
        "Policy sets of the market simulation (subsidy, policy loan, guarantee, required return of equity, long contract, carbon price) and one of them in full. instruments: every instrument a set can have, with its block (parts that only work together), "
        "what it means, units, limits and formulas (get_finance_formulas). sets: the sets there are. rows: those of policy (blank = the first), on or off, block null = no part reads that instrument, wrong = why a row does not fit. "
        "projects: for each candidate project and its actors the row that holds for each instrument in year, its place (project before actor, type, carrier, all; at the same target a row with a region goes first), over = the wider rows it goes before, missing = parts a "
        "block still needs, wrong = what stops the project; equity_return also has without = the return of equity of the project itself, which holds without the policy. unreached: projects no row reaches. plants: the same for plants that stand, of the instruments that act on them (their list plants), year = year of operation. rows[].reaches: whom a row is for by target and region, out = left out, by = the narrower row that holds there. regions: what region can name, region_hint: what to fill in for them. asks: what a block needs where loan terms are stated or from_risk, and which projects that is. targets, contracts: "
        "what applies_to and long_contract can name. rules: how each policy (block) applies, in the order automatic ones are taken, how its yearly limits are shared out, max_policies, forbidden pairs, and problems = what is still missing. "
        "year of the decision: blank = first year of the run settings. project: only this one."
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
        "State instruments of a policy set with their values in RAGNAROK_SimPolicies; a new policy name makes the set. values = {instrument: value}, null removes that row; names, units, limits and what works only "
        "together (all of a block in one call): list_policy_sets. units = {instrument: unit}, needed for a new row where there is a choice (currency/MW or 0-1, a share; rates are 0-1, 0.02 = 2 %). applies_to: all, a "
        "carrier, a type, an actor, a project or, for what acts on it (carbon_price and the carbon_ instruments, long_contract, REC income), a plant that stands; the narrowest holds. region: only in these regions of list_policy_sets (list or commas), together with applies_to, such as solar in one region; blank = everywhere. leave_out: projects and plants it does not hold for, [] clears. Several carriers for one value: a row each, move_policy_instrument(also=true). from_year, to_year: years of the decision it holds in; one instrument can have a row per span of years. region and from_year name the row, so leave it blank for the "
        "row without them. source: where the numbers come from. terms: real or nominal, for rates. priority: which row holds where several fit, the smallest number first and before how narrow they are; blank = the narrowest. What is not given stays, '' clears. long_contract takes the name of a contract of RAGNAROK_SimContracts; ppa that of an offer of RAGNAROK_SimPpaOffers (several with commas), and it must be automatic or chosen (set_policy_rules) and needs ppa_price_rule. "
        "equity_return (0-1, any value above -1) sets the required return of equity of the projects it reaches in place of their own; equity_risk_price makes that return follow from risk at this price of one unit of volatility, not both for one project; risk_free_rate is the rate such a return starts from, not the base_rate of the loan, and is not used where the return is stated. "
        "Carbon: carbon_price in currency/t; carbon_floor = lowest price of a tonne, a charge on top paid to carbon_floor_receiver, or without that row a floor of the allowance price; carbon_paid_share = share to be bought; "
        "carbon_free_benchmark (t/MWh) and carbon_free_amount (t/year, t/MW/year) = free allowances; carbon_receiver is paid (needed with any of them); carbon_surplus_buyer buys what is left, without it that lapses, at carbon_surplus_price (blank: the allowance price); carbon_ceiling = highest price of a tonne, floor included. These hold year by year, so a "
        "rising share is a row per span of years, and in a year without a carbon_price row a tonne costs nothing. With a share below 1 and no benchmark or amount, RAGNAROK_SimMarket needs carbon_in_offer = full, paid or share (then carbon_offer_share). "
        "Nothing has a default: ask the user for every number. Afterwards list_policy_sets shows what is still missing. Guarded when autonomy=manual."
    ),
)
async def set_policy_values(
    policy: str, values: dict[str, float | str | None], applies_to: str = "all", region: list[str] | str = "",
    leave_out: list[str] | str | None = None, from_year: int | None = None, to_year: int | str | None = None, units: dict[str, str] | None = None, source: str | None = None, terms: str | None = None, confirm: bool = False, priority: float | str | None = None
) -> Any:
    choice = {"policy": policy, "values": values, "applies_to": applies_to, "region": region or None, "leave_out": leave_out, "from_year": from_year, "to_year": to_year,
              "units": units, "source": source, "terms": terms, "priority": priority}
    return await _choose("values", f"State {', '.join(values)} of the policy set {policy} for {applies_to}{f' in {region}' if region else ''}.", choice, confirm)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Switch an instrument of a policy set on or off. Off keeps its numbers, and nothing uses them: not the finance, the market, the baseline or a run; a contract that only it opens stays closed. "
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
        "Give an instrument or a whole block of a policy set another target, region or years, or leave single projects and plants out, with its values kept. applies_to, region and from_year say which rows ('' = without one; not given = all). "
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
        "Copy, rename or delete a whole policy set with its rules, pairs and limits. action=copy: every row again under new_name, such as K1 = K0 and more; then set_policy_values adds to it. action=rename: new_name in every row, "
        "and in the run setting policy where it names the set. action=delete: takes its rows away. Guarded when autonomy=manual."
    ),
)
async def change_policy_set(action: Literal["copy", "rename", "delete"], policy: str, new_name: str | None = None, confirm: bool = False) -> Any:
    return await _choose(action, f"{action.capitalize()} the policy set {policy}{f' as {new_name}' if new_name else ''}.", {"policy": policy, "new_name": new_name}, confirm)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "How a policy of a set applies (mandatory, automatic or chosen), and the most policies one project may have. block: a policy of list_policy_sets. applies: mandatory (every project it is for has it; also what holds "
        "without this setting), automatic (a project has it unless it clashes or is refused), chosen (a company applies for it). For a policy with yearly limits (set_policy_limit) also allocation: bids (lowest bid first), "
        "priority (smallest priority of RAGNAROK_SimProjects first), pro_rata (all cut by one share); budget_counts, for a cost limit: spending (the money paid out in each year) or commitment (all of it in the year of the decision); "
        "carry_over: yes = what is left goes on to the next year. For allocation=bids: pays = what a selected project gets for its whole term: stated (the value of the policy), own_bid (pay as bid) or last_bid (all get the bid of "
        "the last one selected); own_bid and last_bid only for investment_subsidy and public_connection (currency/MW), long_contract and rec_income (currency/MWh), and the bid is then in that unit; highest_bid = a higher bid is "
        "refused, '' = none. fallback_worth (currency/MW): what a seller weighing a ppa expects from this policy where a bid pays it, blank = 0. cost_basis: what a cost limit counts: gross (money that goes out) or net (less what a contract pays back, a policy loan repays, and the guarantee fee), blank = gross. max_policies: a whole number, of automatic and chosen ones, '' = no limit; it needs no block. What is not given stays, '' clears. Nothing has a default: ask the "
        "user. Guarded when autonomy=manual."
    ),
)
async def set_policy_rules(
    policy: str, block: str | None = None, applies: Literal["mandatory", "automatic", "chosen", ""] | None = None, allocation: Literal["bids", "priority", "pro_rata", ""] | None = None,
    budget_counts: Literal["spending", "commitment", ""] | None = None, carry_over: Literal["yes", "no", ""] | None = None,
    pays: Literal["stated", "own_bid", "last_bid", ""] | None = None, highest_bid: float | str | None = None, max_policies: int | str | None = None, confirm: bool = False,
    fallback_worth: float | str | None = None, cost_basis: Literal["gross", "net", ""] | None = None
) -> Any:
    choice = {"policy": policy, "block": block, "applies": applies, "allocation": allocation, "budget_counts": budget_counts, "carry_over": carry_over, "pays": pays, "highest_bid": highest_bid,
              "max_policies": max_policies, "fallback_worth": fallback_worth, "cost_basis": cost_basis}
    return await _choose("rules", f"State how {block or 'policies'} of the policy set {policy} {'applies' if block else 'apply'}.", choice, confirm)


@mcp.tool(
    annotations=_EDIT,
    description="The order in which the automatic policies of a set are taken where two do not go together or there are more than max_policies (priority of automatic policies). order: policies of list_policy_sets, the first first; the others follow as they are. Guarded when autonomy=manual.",
)
async def order_policies(policy: str, order: list[str], confirm: bool = False) -> Any:
    return await _choose("order", f"Take the policies of the policy set {policy} in the order {', '.join(order)}.", {"policy": policy, "order": order}, confirm)


@mcp.tool(
    annotations=_EDIT,
    description="Allow or forbid that one project has two policies of a set at the same time (policies used together). Every pair is allowed until it is forbidden; a mandatory policy goes with all. needs (true or false), in place of together: whether first is only had with second. Guarded when autonomy=manual.",
)
async def set_policy_pair(policy: str, first: str, second: str, together: bool = True, confirm: bool = False, needs: bool | None = None) -> Any:
    if needs is not None:
        choice = {"policy": policy, "first": first, "second": second, "needs": "yes" if needs else "no"}
        return await _choose("pair", f"{first} {'needs' if needs else 'does not need'} {second} in the policy set {policy}.", choice, confirm)
    choice = {"policy": policy, "first": first, "second": second, "together": "yes" if together else "no"}
    return await _choose("pair", f"{'Allow' if together else 'Forbid'} {first} together with {second} in the policy set {policy}.", choice, confirm)


@mcp.tool(
    annotations=_EDIT,
    description=(
        "Yearly limit of an automatic or chosen policy (budget, cap) on any of cost (currency), mw, mwh (energy of the first year of operation) and projects (their number); the first that is reached stops. year: only that year, not given = every year without a row "
        "of its own; a year with all blank has no limit. What is not given stays, '' clears, remove=true takes the row away. How it is shared out: set_policy_rules. Guarded when autonomy=manual."
    ),
)
async def set_policy_limit(
    policy: str, block: str, year: int | None = None, cost: float | str | None = None, mw: float | str | None = None, mwh: float | str | None = None, remove: bool = False, confirm: bool = False,
    projects: int | str | None = None
) -> Any:
    choice = {"policy": policy, "block": block, "year": year, "cost": cost, "mw": mw, "mwh": mwh, "projects": projects, "remove": remove or None}
    return await _choose("limit", f"{'Remove' if remove else 'State'} the limit of {block} of the policy set {policy} for {year or 'every year'}.", choice, confirm)


@mcp.tool(
    annotations=_RO,
    description=(
        "Every combination of policies a candidate project may have, each with the MW it lets be built, the price it needs and expects (currency/MWh), profit of the equity (currency/MW, on the start-up day "
        "and as equity_profit_at_decision, which compares projects of different building times), money invested (invested, equity_invested), loan terms, and why one is not available. needs_bid: the policy that takes a bid; "
        "break_even_bid: the bid at which equity earns just its required return, in bid_unit; the lower bid wins, and one above highest_bid is refused. pays: stated, own_bid or last_bid; the finance of the row is at the stated value, so for the other two take the profit from bid_points (equity_profit_at_decision, invested and equity_invested by the amount paid, on straight lines between the points; with last_bid the profit at the own bid is the least). profit_per_bid_unit: the slope just above break-even, exact up to the last point where bid_profit_linear is yes. if_refused: open only once these automatic policies were refused. With ppa: lowest_price, highest_price, buyer, contract_price, contract_mw and contract_mwh of the contract the project could sign if no other project of the year took the buyer; the run matches all of them at once. certificate_price: the RPS price its certificate income uses. year of the decision: blank = first year of the run settings. actor: who builds, needed when more than one may. mw: blank = max_mw. The "
        "number of combinations doubles with every policy that is not mandatory, unless max_policies or pairs bound it. Nothing is changed."
    ),
)
async def list_policy_options(project: str, policy: str, year: int | None = None, actor: str | None = None, mw: float | None = None) -> Any:
    return await get_client().policy_options({"project": project, "policy": policy, "year": year, "actor": actor, "mw": mw})


@mcp.tool(
    annotations=_RO,
    description=(
        "Results of the policies in a market run (who applied, who was selected, money spent, what stopped the rest). years: by year and policy the requests and MW asked for and selected, cost, MWh, the limits with what was carried over, and limited_by = which limit "
        "stopped requests. requests: each application, by rank, with selected, refused or not_used, the MW given, what is paid where a bid is paid, the buyer, price and size of a ppa that was signed, and why; offset and limit page them. year, block, project: only these. A run whose policies are all mandatory has none."
    ),
)
async def get_policy_results(run: str, year: int | None = None, block: str = "", project: str = "", offset: int = 0, limit: int | None = None) -> Any:
    client = get_client()
    of_year = {} if year is None else {"year": year}
    years: list[dict[str, Any]] = []
    while True:
        page = await client.get_market_table(run, "policy_years", of_year | ({"block": block} if block else {}), None, None, len(years), None)
        years += page["rows"]
        if not page["rows"] or len(years) >= page["total"]:
            break
    requests = await client.get_market_table(run, "policy_requests", of_year | ({"project": project} if project else {}), None, None, offset, limit)
    return {"years": years, "requests": {k: requests[k] for k in ("total", "offset", "limit", "rows")}}


# Tool areas (see catalogue.py).
declare_areas(
    dict.fromkeys(
        ("list_policy_sets", "set_policy_values", "switch_policy_instrument", "move_policy_instrument", "change_policy_set", "set_policy_rules", "order_policies", "set_policy_pair", "set_policy_limit",
         "list_policy_options", "get_policy_results"),
        "market",
    )
)
