"""Which instruments of a policy set reach a stage that is optimised, and the notes that say so.

A planner that minimises cost sees costs. What a policy adds to a cost or takes off it moves the plan; what it only moves from one actor to another does not.
"""

from __future__ import annotations

from ..exchange import Row, Tables, is_blank
from ..market_baseline.inputs import SETTINGS, settings_of
from ..project_finance.inputs import INSTRUMENTS, lever

POLICIES = "RAGNAROK_SimPolicies"
#: The yearly cost of a project (LT).
PROJECT_COST = "the yearly cost of a project"
#: The cost of running a plant (LT, MT, ST).
RUNNING_COST = "the running cost of a plant"
#: instrument as :func:`lever` names it -> the cost it is a part of. What is not here has no effect on an optimised stage, or a partial one (:data:`WITHOUT`).
ACTS: dict[str, str] = {
    "investment_subsidy": PROJECT_COST, "public_connection": PROJECT_COST, "interest_support": PROJECT_COST, "policy_loan": PROJECT_COST, "guarantee": PROJECT_COST,
    "foreign_capital": PROJECT_COST, "base_rate": PROJECT_COST, "carbon_price": RUNNING_COST,
}
#: instrument -> why a cost-minimising planner does not see it, or which part of it.
WITHOUT: dict[str, str] = {
    "long_contract": "the price of a contract is a payment between actors and does not change what is built; only the loan terms that come with it change the cost of a project",
    "rec_income": "the price of a certificate is a payment between actors and does not change what is built",
}


def chosen(tables: Tables, step: Row) -> list[str]:
    """The instruments that the policy set of the run states for the years of the step."""
    name, first, last = step.get("policy"), int(str(step["start"])[:4]), int(str(step["end"])[:4])
    if is_blank(name):
        return []
    out = [
        lever(str(r["instrument"])) for r in tables.get(POLICIES) or []
        if str(r["policy"]) == str(name) and (is_blank(r.get("from_year")) or int(r["from_year"]) <= last) and (is_blank(r.get("to_year")) or int(r["to_year"]) >= first)
    ]
    return list(dict.fromkeys(out))


def notes(tables: Tables, step: Row, stage: str) -> list[str]:
    """What the policy set of the run cannot do in an optimised ``stage`` (``LT``, ``MT`` or ``ST``)."""
    found = chosen(tables, step)
    if stage != "LT":  # what is built is decided elsewhere; only the running cost is a cost here
        silent = [i for i in found if ACTS.get(i) != RUNNING_COST]
        return [f"Policy: {', '.join(silent)} change no running cost, so the optimised {stage} does not see them. The ledger settles what they pay."] if silent else []
    out = [f"Policy: {i} does not act on an optimised LT: {WITHOUT[i]}." for i in found if i in WITHOUT]
    if settings_of(tables).word("project_cost") == "no_policy" and (off := [i for i in found if ACTS.get(i) == PROJECT_COST]):
        out.append(f"Policy: {', '.join(off)} are left out of the cost of a project, because project_cost is no_policy in {SETTINGS}.")
    return out


def covered() -> set[str]:
    """Every instrument that this file knows, as the sheet names them."""
    return {i for i in INSTRUMENTS if lever(i) in ACTS or lever(i) in WITHOUT}
