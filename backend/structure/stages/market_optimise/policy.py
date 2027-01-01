"""Which instruments of a policy set reach a stage that is optimised, and the notes that say so.

A planner that minimises cost sees costs. What a policy adds to a cost or takes off it moves the plan; what it only moves from one actor to another does not.
"""

from __future__ import annotations

from backend.app.exchange import Row, Tables
from backend.app.hook_registry.table import use

from ..market_baseline.inputs import SETTINGS, settings_of

acting = use("support.acting")
entries = use("support.entries")
Reach = use("support.Reach")
holds_in = use("support.holds_in")
CHOSEN = use("support.CHOSEN")
lever = use("project_finance.lever")

#: The yearly cost of a project (LT).
PROJECT_COST = "the yearly cost of a project"
#: The cost of running a plant (LT, MT, ST).
RUNNING_COST = "the running cost of a plant"
#: The yearly cost of a wider line (LT), where the project says who finances the grid.
LINE_COST = "the yearly cost of a line"
#: instrument as :func:`lever` names it -> the cost it is a part of. What is not here has no effect on an optimised stage, or a partial one (:data:`WITHOUT`).
ACTS: dict[str, str] = {
    "investment_subsidy": PROJECT_COST, "public_connection": PROJECT_COST, "interest_support": PROJECT_COST, "policy_loan": PROJECT_COST, "guarantee": PROJECT_COST,
    "foreign_capital": PROJECT_COST, "base_rate": PROJECT_COST, "equity_return": PROJECT_COST, "equity_risk_price": PROJECT_COST, "risk_free_rate": PROJECT_COST, "carbon_price": RUNNING_COST, "grid_grant": LINE_COST, "grid_loan": LINE_COST,
}
#: instrument -> why a cost-minimising planner does not see it, or which part of it.
WITHOUT: dict[str, str] = {
    "long_contract": "the price of a contract is a payment between actors and does not change what is built; only the loan terms that come with it change the cost of a project",
    "ppa": "a contract between a seller and a buyer is a payment between actors, and nobody looks for a partner in an optimised LT",
    "rec_income": "the price of a certificate is a payment between actors and does not change what is built",
}


def chosen(tables: Tables, step: Row) -> list[str]:
    """The instruments that the policy set of the run has in the years of the step, by the one rule of the sheet: a row that is off is none."""
    first, last = int(str(step["start"])[:4]), int(str(step["end"])[:4])
    rows = acting(tables, step.get("policy"))
    return list(dict.fromkeys(lever(str(r["instrument"])) for i, r in rows if any(holds_in(i, r, y) for y in range(first, last + 1))))


def notes(tables: Tables, step: Row, stage: str) -> list[str]:
    """What the policy set of the run cannot do in an optimised ``stage`` (``LT``, ``MT`` or ``ST``)."""
    found = chosen(tables, step)
    if stage != "LT":  # what is built is decided elsewhere; only the running cost is a cost here
        silent = [i for i in found if ACTS.get(i) != RUNNING_COST]
        return [f"Policy: {', '.join(silent)} change no running cost, so the optimised {stage} does not see them. The ledger settles what they pay."] if silent else []
    out = [f"Policy: {i} does not act on an optimised LT: {WITHOUT[i]}." for i in found if i in WITHOUT]
    rules = Reach(tables).rules(step.get("policy"))
    if closed := [b for b in rules.order if b in {str(entries()[str(r["instrument"])]["block"]) for _, r in acting(tables, step.get("policy"))} and rules.applies(b) == CHOSEN]:
        out.append(f"Policy: {', '.join(closed)} must be chosen by a company, and nobody chooses in an optimised LT, so no project gets them. Mandatory and automatic policies hold.")
    if settings_of(tables).word("project_cost") == "no_policy" and (off := [i for i in found if ACTS.get(i) in (PROJECT_COST, LINE_COST)]):
        out.append(f"Policy: {', '.join(off)} are left out of the cost of what is built, because project_cost is no_policy in {SETTINGS}.")
    return out


def covered() -> set[str]:
    """Every instrument that this file knows, as the sheet names them."""
    return {i for i in entries() if lever(i) in ACTS or lever(i) in WITHOUT}
